"""Claude's own hidden Chrome, driven through the DevTools protocol over a pipe.

Why: a browser task (testing a Chrome extension, checking a page, reading console errors) needs a
real Chrome, but the user's Chrome is theirs and new Chrome versions ignore --load-extension.
This Chrome runs with its own profile, invisibly (Windows: GhostDesk's hidden desktop; macOS: a
hidden app), and loads unpacked extensions through Extensions.loadUnpacked, the supported way.
Console messages of every page, service worker and extension page are collected as they happen."""
import base64
import collections
import json
import os
import subprocess
import sys
import threading
import time

IS_MAC = sys.platform == "darwin"
WATCH = ("page", "service_worker", "background_page", "worker", "shared_worker", "other")


def _data_dir():
    d = os.environ.get("CLAUDE_PLUGIN_DATA") or os.environ.get("GHOSTDESK_DATA")
    if not d:
        d = (os.path.expanduser("~/Library/Application Support/GhostDesk") if IS_MAC else
             os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "GhostDesk"))
    os.makedirs(d, exist_ok=True)
    return d


def find_chrome():
    env = os.environ.get("GHOSTDESK_CHROME")
    if env and os.path.exists(env):
        return env
    if IS_MAC:
        names = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                 os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                 "/Applications/Chromium.app/Contents/MacOS/Chromium",
                 "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    else:
        pf = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        names = [os.path.join(p, "Google", "Chrome", "Application", "chrome.exe") for p in pf if p]
        names += [os.path.join(p, "Microsoft", "Edge", "Application", "msedge.exe") for p in pf if p]
    for n in names:
        if os.path.exists(n):
            return n
    raise RuntimeError("Chrome not found; set GHOSTDESK_CHROME to its executable")


# ---------------------------------------------------------------- starting Chrome with the pipe
def _spawn_win(cmdline, desktop, minimized=False):
    """CreateProcess on the hidden desktop, handing Chrome our pipe ends as its fd 3 and fd 4."""
    import ctypes
    import ctypes.wintypes as wt
    import struct
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class SA(ctypes.Structure):
        _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wt.BOOL)]

    class SI(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR),
                    ("lpTitle", wt.LPWSTR), ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD),
                    ("dwYSize", wt.DWORD), ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD),
                    ("dwFillAttribute", wt.DWORD), ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD),
                    ("cbReserved2", wt.WORD), ("lpReserved2", ctypes.c_void_p), ("hStdInput", wt.HANDLE),
                    ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE)]

    class PI(ctypes.Structure):
        _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD),
                    ("dwThreadId", wt.DWORD)]

    def pipe(child_reads):
        sa = SA(ctypes.sizeof(SA), None, True)
        r, w = wt.HANDLE(), wt.HANDLE()
        if not k32.CreatePipe(ctypes.byref(r), ctypes.byref(w), ctypes.byref(sa), 1 << 20):
            raise OSError(ctypes.get_last_error(), "CreatePipe")
        k32.SetHandleInformation(w if child_reads else r, 1, 0)   # our end is not inherited
        return r, w

    in_r, in_w = pipe(True)
    out_r, out_w = pipe(False)
    # the C runtime's way to pass fds to a child: count, one flag byte per fd, one handle per fd
    blob = (struct.pack("<I", 5) + bytes([0, 0, 0, 0x09, 0x09])        # FOPEN | FPIPE
            + struct.pack("<5Q", *([2 ** 64 - 1] * 3), in_r.value, out_w.value))
    buf = ctypes.create_string_buffer(blob, len(blob))
    si = SI()
    si.cb = ctypes.sizeof(SI)
    si.lpDesktop = "WinSta0\\" + desktop
    if minimized:                      # straight to the taskbar, never over the user's windows
        si.dwFlags = 0x1               # STARTF_USESHOWWINDOW
        si.wShowWindow = 7             # SW_SHOWMINNOACTIVE
    si.cbReserved2 = len(blob)
    si.lpReserved2 = ctypes.addressof(buf)
    pi = PI()
    if not k32.CreateProcessW(None, ctypes.create_unicode_buffer(cmdline), None, None, True,
                              0x08000000, None, None, ctypes.byref(si), ctypes.byref(pi)):
        raise OSError(ctypes.get_last_error(), "CreateProcess chrome")
    k32.CloseHandle(in_r)
    k32.CloseHandle(out_w)
    k32.CloseHandle(pi.hThread)

    def write(data):
        n = wt.DWORD()
        if not k32.WriteFile(in_w, data, len(data), ctypes.byref(n), None):
            raise OSError("Chrome is gone")

    def read():
        tmp = ctypes.create_string_buffer(1 << 16)
        got = wt.DWORD()
        if not k32.ReadFile(out_r, tmp, len(tmp), ctypes.byref(got), None) or not got.value:
            return b""
        return tmp.raw[:got.value]

    def alive():
        code = wt.DWORD()
        k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        return code.value == 259

    return pi.dwProcessId, write, read, alive


def _spawn_mac(argv):
    in_r, in_w = os.pipe()
    out_r, out_w = os.pipe()

    def child():
        os.dup2(in_r, 3)
        os.dup2(out_w, 4)
    p = subprocess.Popen(argv, preexec_fn=child, pass_fds=(in_r, out_w),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.close(in_r)
    os.close(out_w)

    def write(data):
        os.write(in_w, data)

    def read():
        return os.read(out_r, 1 << 16)
    return p.pid, write, read, lambda: p.poll() is None


# ---------------------------------------------------------------- the browser
class Chrome:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.next_id = 0
        self.replies = {}
        self.cv = threading.Condition()
        self.targets = {}          # targetId -> info
        self.sessions = {}         # targetId -> sessionId
        self.sess_target = {}      # sessionId -> targetId
        self.logs = collections.deque(maxlen=2000)
        self.extensions = {}       # path -> id
        self.current = None        # the tab Claude opened last
        self.pid = None
        self.forget = set()        # ids of calls nobody waits for
        self.attaching = set()     # targets an attach was sent for

    # -- wire
    def _reader(self, read):
        buf = b""
        while True:
            try:
                chunk = read()
            except OSError:
                chunk = b""
            if not chunk:
                break
            buf += chunk
            while b"\0" in buf:
                raw, buf = buf.split(b"\0", 1)
                try:
                    m = json.loads(raw)
                except ValueError:
                    continue
                if "id" in m:
                    if m["id"] in self.forget:
                        self.forget.discard(m["id"])
                        continue
                    with self.cv:
                        self.replies[m["id"]] = m
                        self.cv.notify_all()
                else:
                    try:
                        self._event(m)
                    except Exception:  # noqa: BLE001
                        pass
        self.proc = None

    def _send(self, method, params=None, session=None, forget=False):
        with self.lock:
            self.next_id += 1
            i = self.next_id
            if forget:
                self.forget.add(i)
            msg = {"id": i, "method": method, "params": params or {}}
            if session:
                msg["sessionId"] = session
            self.write(json.dumps(msg).encode() + b"\0")
        return i

    def call(self, method, params=None, session=None, timeout=30):
        i = self._send(method, params, session)
        end = time.time() + timeout
        with self.cv:
            while i not in self.replies:
                left = end - time.time()
                if left <= 0:
                    raise TimeoutError(f"{method}: Chrome did not answer in {timeout} s")
                self.cv.wait(left)
            m = self.replies.pop(i)
        if "error" in m:
            raise RuntimeError(f"{method}: {m['error'].get('message')} {m['error'].get('data', '')}".strip())
        return m.get("result", {})

    # -- events: attach to every page / worker and collect its console
    def _event(self, m):
        meth, p = m.get("method"), m.get("params", {})
        if meth in ("Target.targetCreated", "Target.targetInfoChanged"):
            t = p["targetInfo"]
            self.targets[t["targetId"]] = t
            if t["type"] in WATCH and t["targetId"] not in self.sessions and t["targetId"] not in self.attaching:
                self._send("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True}, forget=True)
        elif meth == "Target.targetDestroyed":
            self.targets.pop(p["targetId"], None)
            s = self.sessions.pop(p["targetId"], None)
            self.sess_target.pop(s, None)
        elif meth == "Target.attachedToTarget":
            t, s = p["targetInfo"], p["sessionId"]
            self.targets[t["targetId"]] = t
            if t["targetId"] in self.sessions:      # attached twice: keep one, or logs come doubled
                self._send("Target.detachFromTarget", {"sessionId": s}, forget=True)
                return
            self.sessions[t["targetId"]] = s
            self.sess_target[s] = t["targetId"]
            for x in ("Runtime.enable", "Log.enable", "Runtime.runIfWaitingForDebugger"):
                self._send(x, session=s, forget=True)
        elif meth == "Target.detachedFromTarget":
            tid = self.sess_target.pop(p.get("sessionId"), None)
            if tid:
                self.sessions.pop(tid, None)
        elif meth == "Runtime.consoleAPICalled":
            args = [a.get("value") if "value" in a else a.get("description", a.get("type"))
                    for a in p.get("args", [])]
            fr = (p.get("stackTrace") or {}).get("callFrames") or [{}]
            self._log(m, p.get("type", "log"), " ".join(str(a) for a in args),
                      f"{fr[0].get('url', '')}:{fr[0].get('lineNumber', -1) + 1}" if fr[0] else "")
        elif meth == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails", {})
            ex = d.get("exception", {})
            self._log(m, "error", ex.get("description") or d.get("text", ""),
                      f"{d.get('url', '')}:{d.get('lineNumber', -1) + 1}")
        elif meth == "Log.entryAdded":
            e = p.get("entry", {})
            self._log(m, e.get("level", "info"), e.get("text", ""), e.get("url", ""))

    def _log(self, m, level, text, where):
        t = self.targets.get(self.sess_target.get(m.get("sessionId")), {})
        self.logs.append({"t": time.strftime("%H:%M:%S"), "level": level, "text": text[:2000],
                          "where": where, "target": t.get("type", "?"), "url": t.get("url", "")[:200]})

    # -- lifecycle
    def ensure(self, desktop=None, on_start=None, minimized=False):
        if self.proc and self.proc():
            return False
        exe = find_chrome()
        prof = os.path.join(_data_dir(), "chrome-profile")
        flags = ["--remote-debugging-pipe", "--enable-unsafe-extension-debugging",
                 f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
                 "--force-renderer-accessibility",
                 "--window-size=1366,900",
                 # it keeps working while covered by the user's windows
                 "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                 "--disable-background-timer-throttling",
                 "--disable-features=CalculateNativeWinOcclusion,Translate,TranslateUI",
                 "about:blank"]
        if IS_MAC:
            self.pid, self.write, read, self.proc = _spawn_mac([exe] + flags)
        else:
            cmd = f'"{exe}" ' + " ".join(f'"{f}"' if " " in f else f for f in flags)
            self.pid, self.write, read, self.proc = _spawn_win(cmd, desktop, minimized)
        self.targets.clear()
        self.sessions.clear()
        self.sess_target.clear()
        threading.Thread(target=self._reader, args=(read,), daemon=True).start()
        if on_start:
            on_start(self.pid)
        self.call("Target.setDiscoverTargets", {"discover": True}, timeout=40)
        for path in list(self.extensions):       # a restarted Chrome gets its extensions back
            self.extensions[path] = self.call("Extensions.loadUnpacked", {"path": path})["id"]
        return True

    def close(self):
        if self.proc and self.proc():
            try:
                self.call("Browser.close", timeout=5)
            except Exception:  # noqa: BLE001
                pass
        self.proc = None
        return "Claude's Chrome closed"

    # -- helpers
    def pages(self):
        return [t for t in self.targets.values() if t["type"] == "page"]

    def resolve(self, tab=""):
        end = time.time() + (4 if tab else 0)
        while True:
            try:
                return self._resolve(tab)
            except RuntimeError:
                if time.time() > end:
                    raise
                time.sleep(0.2)

    def _resolve(self, tab=""):
        """tab: a target id, a part of its URL or title, an extension id, 'worker' for the
        extension service worker; empty = the tab Claude opened last."""
        ts = list(self.targets.values())
        if not tab:
            if self.current in self.targets:
                return self.current
            pg = self.pages()
            if pg:
                return pg[0]["targetId"]
            raise RuntimeError("no tab open; call chrome_open first")
        if tab in self.targets:
            return tab
        if tab in ("worker", "service_worker", "background"):
            ws = [t for t in ts if t["type"] in ("service_worker", "background_page")
                  and t["url"].startswith("chrome-extension://")]
            if ws:
                return ws[0]["targetId"]
        low = tab.lower()
        for kinds in (("page",), WATCH):
            for t in ts:
                if t["type"] in kinds and (low in t["url"].lower() or low in t.get("title", "").lower()):
                    return t["targetId"]
        raise RuntimeError(f"no tab or worker matches {tab!r}; see chrome_tabs")

    def session(self, tid):
        end = time.time() + 5
        while tid in self.attaching and tid not in self.sessions and time.time() < end:
            time.sleep(0.05)
        if tid not in self.sessions:
            self.attaching.add(tid)
            s = self.call("Target.attachToTarget", {"targetId": tid, "flatten": True})["sessionId"]
            time.sleep(0.05)                     # its attachedToTarget event may still be on the way
            if self.sessions.setdefault(tid, s) == s:   # the event handler may have kept an older one
                self.sess_target[s] = tid
        return self.sessions[tid]

    def wait_loaded(self, s, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            try:
                r = self.call("Runtime.evaluate", {"expression": "document.readyState", "returnByValue": True},
                              s, timeout=5)
                if r.get("result", {}).get("value") == "complete":
                    return True
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        return False

    # -- tools
    def load_extension(self, path):
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.exists(os.path.join(path, "manifest.json")):
            raise RuntimeError(f"no manifest.json in {path}")
        self.extensions[path] = self.call("Extensions.loadUnpacked", {"path": path})["id"]
        return self.extensions[path]

    def open(self, url="", extension="", new_tab=True):
        out = {}
        if extension:
            out["extension_id"] = self.load_extension(extension)
        if url:
            blank = [t for t in self.pages() if t["url"] in ("about:blank", "chrome://newtab/")]
            if (new_tab or not self.current) and len(self.pages()) == 1 and blank:
                # the first page goes into the start tab, so the window shows it when the user looks
                tid = blank[0]["targetId"]
                self.call("Page.navigate", {"url": url}, self.session(tid))
            elif new_tab or not self.current:
                tid = self.call("Target.createTarget", {"url": url, "background": True})["targetId"]
            else:
                tid = self.resolve("")
                self.call("Page.navigate", {"url": url}, self.session(tid))
            self.current = tid
            s = self.session(tid)
            out["loaded"] = self.wait_loaded(s)
            time.sleep(0.6)                       # content scripts run just after the load
            info = self.call("Runtime.evaluate", {"expression": "[document.title, location.href]",
                                                  "returnByValue": True}, s)["result"].get("value")
            out.update(tab=tid, title=info[0] if info else "", url=info[1] if info else url)
        out["extensions"] = {os.path.basename(p): i for p, i in self.extensions.items()}
        return out

    def reload(self, reload_tabs=True):
        done = {}
        for path in list(self.extensions):
            done[os.path.basename(path)] = self.load_extension(path)
        n = 0
        if reload_tabs:
            for t in self.pages():
                if not t["url"].startswith(("about:", "chrome:")):
                    self.call("Page.reload", {"ignoreCache": True}, self.session(t["targetId"]))
                    n += 1
            for t in self.pages():
                if not t["url"].startswith(("about:", "chrome:")):
                    self.wait_loaded(self.session(t["targetId"]), timeout=10)
            time.sleep(0.6)
        return {"reloaded_extensions": done, "reloaded_tabs": n}

    def eval(self, js, tab=""):
        tid = self.resolve(tab)
        r = self.call("Runtime.evaluate", {"expression": js, "returnByValue": True, "awaitPromise": True,
                                           "userGesture": True, "replMode": True}, self.session(tid))
        if r.get("exceptionDetails"):
            d = r["exceptionDetails"]
            return "ERROR: " + ((d.get("exception") or {}).get("description") or d.get("text", ""))
        v = r.get("result", {})
        return v.get("value", v.get("description", v.get("type")))

    def tabs(self):
        return [{"id": t["targetId"], "type": t["type"], "title": t.get("title", "")[:80],
                 "url": t["url"][:200], "current": t["targetId"] == self.current}
                for t in self.targets.values() if t["type"] in WATCH]

    def console(self, tab="", errors_only=False, clear=True, limit=150):
        rows = list(self.logs)
        if tab:
            low = tab.lower()
            rows = [r for r in rows if low in r["url"].lower() or low in r["target"]]
        if errors_only:
            rows = [r for r in rows if r["level"] in ("error", "assert", "warning", "warn")]
        if clear:
            self.logs.clear()
        return rows[-limit:]

    def screenshot(self, tab="", full_page=False):
        s = self.session(self.resolve(tab))
        r = self.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": full_page}, s)
        return base64.b64decode(r["data"])
