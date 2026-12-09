"""GhostDesk macOS backend: drive Mac apps in the background through the Accessibility API.

Same method names as the Windows backend (winbg.WinBG), so server.py is shared.
- hidden=True: apps Claude launches itself start hidden (`open -g -j`) and stay hidden; the user
  never sees them, Accessibility still reaches their windows.
- hidden=False: the user's own apps, without moving their mouse or taking focus.
Needs two permissions for the app that runs this server (Claude): Accessibility and Screen Recording.
"""
import json
import math
import os
import subprocess
import tempfile
import time

import AppKit
import ApplicationServices as AX
import Quartz

EV_DIR = os.path.expanduser("~/Library/Application Support/GhostDesk")
EV_FILE = os.path.join(EV_DIR, "events.jsonl")
GHOST_ALIVE = os.path.join(EV_DIR, "ghost.alive")
HERE = os.path.dirname(os.path.abspath(__file__))
HIDDEN_DESKTOP = "hidden"

INTERACTIVE = {"AXButton", "AXCheckBox", "AXRadioButton", "AXTextField", "AXTextArea", "AXComboBox",
               "AXPopUpButton", "AXMenuItem", "AXMenuBarItem", "AXLink", "AXSlider", "AXTab", "AXRow",
               "AXCell", "AXDisclosureTriangle", "AXIncrementor", "AXSearchField", "AXSecureTextField",
               "AXMenuButton", "AXSwitch", "AXToggle", "AXStaticText", "AXWebArea"}
ROLE_TYPES = {"Button": "AXButton", "Edit": "AXTextField", "Text": "AXStaticText", "CheckBox": "AXCheckBox",
              "ListItem": "AXRow", "MenuItem": "AXMenuItem", "Document": "AXTextArea", "Link": "AXLink",
              "ComboBox": "AXComboBox", "Slider": "AXSlider", "TabItem": "AXRadioButton", "Window": "AXWindow"}


def emit(kind, **data):
    data.update(kind=kind, ts=time.time())
    try:
        os.makedirs(EV_DIR, exist_ok=True)
        if os.path.exists(EV_FILE) and os.path.getsize(EV_FILE) > 2_000_000:
            open(EV_FILE, "w").close()
        with open(EV_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False) + "\n")
    except OSError:
        pass


def ghost_alive():
    try:
        return time.time() - os.path.getmtime(GHOST_ALIVE) < 3
    except OSError:
        return False


def start_ghost(wait=4.0):
    if ghost_alive():
        return "already running"
    import sys
    os.makedirs(EV_DIR, exist_ok=True)
    log = open(os.path.join(EV_DIR, "ghost.log"), "a")
    subprocess.Popen([sys.executable, os.path.join(HERE, "ghost_mac.py")], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=log, stderr=log)
    end = time.time() + wait
    while time.time() < end and not ghost_alive():
        time.sleep(0.1)
    return "started" if ghost_alive() else "did not start"


def user_in_fullscreen():
    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    if not app:
        return False
    win = _ax(AX.AXUIElementCreateApplication(app.processIdentifier()), "AXFocusedWindow")
    return bool(win and _ax(win, "AXFullScreen"))


def trusted(prompt=False):
    opts = {AX.kAXTrustedCheckOptionPrompt: bool(prompt)}
    return bool(AX.AXIsProcessTrustedWithOptions(opts))


# ---------------------------------------------------------------- AX helpers
def _ax(el, attr):
    try:
        err, v = AX.AXUIElementCopyAttributeValue(el, attr, None)
        return v if err == 0 else None
    except Exception:
        return None


def _point(v):
    if v is None:
        return None
    ok, p = AX.AXValueGetValue(v, AX.kAXValueCGPointType, None)
    return (p.x, p.y) if ok else None


def _size(v):
    if v is None:
        return None
    ok, s = AX.AXValueGetValue(v, AX.kAXValueCGSizeType, None)
    return (s.width, s.height) if ok else None


def _rect(el):
    p, s = _point(_ax(el, "AXPosition")), _size(_ax(el, "AXSize"))
    if not p or not s:
        return None
    return [int(p[0]), int(p[1]), int(s[0]), int(s[1])]


def _actions(el):
    try:
        err, names = AX.AXUIElementCopyActionNames(el, None)
        return list(names or []) if err == 0 else []
    except Exception:
        return []


def _settable(el, attr):
    try:
        err, ok = AX.AXUIElementIsAttributeSettable(el, attr, None)
        return err == 0 and bool(ok)
    except Exception:
        return False


def _text(v):
    if v is None:
        return ""
    if isinstance(v, (str, int, float, bool)):
        return str(v)
    try:
        return str(v)
    except Exception:
        return ""


class MacBG:
    def __init__(self, desktop=None):
        self.desktop = desktop          # "hidden" = apps Claude launched itself, kept hidden
        self.prefix = "h" if desktop else "e"
        self.refs = {}
        self.ref_win = {}
        self.n = 0
        self.my_pids = set()            # apps this backend launched hidden

    # ---------------- windows ----------------
    def _windows(self):
        opts = Quartz.kCGWindowListOptionAll | Quartz.kCGWindowListExcludeDesktopElements
        infos = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []
        out = []
        for w in infos:
            if w.get("kCGWindowLayer", 0) != 0:
                continue
            b = w.get("kCGWindowBounds") or {}
            if b.get("Width", 0) < 40 or b.get("Height", 0) < 40:
                continue
            pid = int(w.get("kCGWindowOwnerPID", 0))
            out.append({"hwnd": int(w["kCGWindowNumber"]), "pid": pid, "title": w.get("kCGWindowName") or "",
                        "process": w.get("kCGWindowOwnerName") or "", "on_screen": bool(w.get("kCGWindowIsOnscreen")),
                        "rect": [int(b.get("X", 0)), int(b.get("Y", 0)), int(b.get("Width", 0)), int(b.get("Height", 0))]})
        return out

    def _is_hidden_app(self, pid):
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        return pid in self.my_pids or bool(app and app.isHidden() and pid in self.my_pids)

    def list_windows(self, filter=""):
        f = (filter or "").lower()
        res = []
        for w in self._windows():
            mine = w["pid"] in self.my_pids
            if bool(self.desktop) != mine and not f:
                continue
            if f and f not in w["title"].lower() and f not in w["process"].lower():
                continue
            res.append({"hwnd": w["hwnd"], "title": w["title"], "process": w["process"], "pid": w["pid"],
                        "minimized": not w["on_screen"], "rect": w["rect"]})
        return res

    def resolve_window(self, window):
        if isinstance(window, int) or (isinstance(window, str) and window.isdigit()):
            return int(window)
        wins = self.list_windows(window or "")
        if not wins:
            raise ValueError(f"no window matches {window!r}")
        return wins[0]["hwnd"]

    def _win_info(self, wid):
        for w in self._windows():
            if w["hwnd"] == int(wid):
                return w
        raise ValueError(f"window {wid} is gone")

    def _ax_window(self, wid):
        """AXUIElement of a CGWindow: same app, best match of title and frame."""
        info = self._win_info(wid)
        app = AX.AXUIElementCreateApplication(info["pid"])
        best, score = None, -1
        for w in _ax(app, "AXWindows") or []:
            s = 0
            if (_ax(w, "AXTitle") or "") == info["title"]:
                s += 2
            r = _rect(w)
            if r and abs(r[0] - info["rect"][0]) < 4 and abs(r[1] - info["rect"][1]) < 4:
                s += 3
            if s > score:
                best, score = w, s
        if best is None:
            raise ValueError("this window has no accessibility tree (grant Accessibility to Claude)")
        return best, info

    # ---------------- launch / window actions ----------------
    @staticmethod
    def _pids():
        # NSWorkspace.runningApplications only refreshes inside a Cocoa run loop; ps is always current
        out = subprocess.run(["ps", "-axo", "pid="], capture_output=True, text=True).stdout
        return {int(x) for x in out.split()}

    def launch(self, target, args="", no_focus=True, cwd=None):
        before = self._pids()
        cmd = ["open", "-g"]
        if self.desktop:
            cmd += ["-j", "-n"]          # hidden, own instance
        if "://" in target or target.startswith("x-apple") or os.path.exists(target):
            cmd.append(target)
        else:
            cmd += ["-a", target]
        if args:
            cmd += ["--args"] + args.split()
        subprocess.run(cmd, cwd=cwd, check=True, capture_output=True)
        for _ in range(40):
            apps = []
            for p in self._pids() - before:
                a = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(p)
                if a is not None and a.activationPolicy() != AppKit.NSApplicationActivationPolicyProhibited:
                    apps.append(a)
            if apps:
                for a in apps:
                    if self.desktop:
                        self.my_pids.add(a.processIdentifier())
                        self._hide_now(a.processIdentifier())
                if self.desktop:
                    self._start_keeper()
                    end = time.time() + 3      # apps open their first windows a moment later
                    while time.time() < end:
                        for p in list(self.my_pids):
                            self._hide_now(p)
                        time.sleep(0.1)
                return f"launched pid {apps[0].processIdentifier()}" + (" (hidden)" if self.desktop else "")
            time.sleep(0.25)
        return "launched (already running: it went to the background, no focus taken)"

    @staticmethod
    def _hide_now(pid):
        """Hide an app through Accessibility (always current, unlike NSRunningApplication)."""
        app = AX.AXUIElementCreateApplication(pid)
        if _ax(app, "AXHidden") is not True:
            AX.AXUIElementSetAttributeValue(app, "AXHidden", True)

    def _start_keeper(self):
        """Claude's programs must never pop up by themselves: re-hide them if anything unhides
        them - except while the user has brought one forward themselves to watch."""
        if getattr(self, "_keeper", None):
            return
        import threading

        def keep():
            while True:
                for p in list(self.my_pids):
                    try:
                        a = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(p)
                        if a is not None and a.isActive():
                            continue   # the user opened it from the Dock to watch Claude: let them
                        self._hide_now(p)
                    except Exception:
                        self.my_pids.discard(p)
                time.sleep(0.2)
        self._keeper = threading.Thread(target=keep, daemon=True)
        self._keeper.start()

    def window_action(self, window, action, x=None, y=None, w=None, h=None):
        wid = self.resolve_window(window)
        el, info = self._ax_window(wid)
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(info["pid"])
        if action == "minimize":
            AX.AXUIElementSetAttributeValue(el, "AXMinimized", True)
        elif action == "restore":
            if app and app.isHidden() and info["pid"] not in self.my_pids:
                app.unhide()
            AX.AXUIElementSetAttributeValue(el, "AXMinimized", False)
        elif action == "maximize":
            AX.AXUIElementPerformAction(el, "AXZoomWindow")
        elif action == "close":
            btn = _ax(el, "AXCloseButton")
            if btn:
                AX.AXUIElementPerformAction(btn, "AXPress")
        elif action == "move":
            if x is not None:
                AX.AXUIElementSetAttributeValue(el, "AXPosition", AX.AXValueCreate(AX.kAXValueCGPointType, Quartz.CGPoint(x, y)))
            if w is not None:
                AX.AXUIElementSetAttributeValue(el, "AXSize", AX.AXValueCreate(AX.kAXValueCGSizeType, Quartz.CGSize(w, h)))
        elif action == "focus":
            if app:
                app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
            AX.AXUIElementPerformAction(el, "AXRaise")
        elif action == "to_back":
            pass
        else:
            raise ValueError("unknown action")
        return f"{action} ok"

    # ---------------- tree / find ----------------
    def _ref(self, el, wid):
        self.n += 1
        r = f"{self.prefix}{self.n}"
        self.refs[r] = el
        self.ref_win[r] = wid
        return r

    def element(self, ref):
        if ref not in self.refs:
            raise ValueError(f"unknown ref {ref}: run ui_tree/ui_find again")
        return self.refs[ref]

    def _info(self, el):
        role = _ax(el, "AXRole") or ""
        name = _ax(el, "AXTitle") or _ax(el, "AXDescription") or ""
        if not name and role in ("AXStaticText",):
            name = _text(_ax(el, "AXValue"))
        value = _ax(el, "AXValue")
        acts = _actions(el)
        can = []
        if "AXPress" in acts or "AXConfirm" in acts:
            can.append("invoke")
        if role in ("AXCheckBox", "AXSwitch", "AXToggle"):
            can.append("toggle")
        if role in ("AXRow", "AXRadioButton", "AXTab", "AXCell"):
            can.append("select")
        if "AXShowMenu" in acts or role in ("AXPopUpButton", "AXComboBox", "AXDisclosureTriangle"):
            can.append("expand")
        if _settable(el, "AXValue"):
            can.append("value")
        if role in ("AXSlider", "AXIncrementor"):
            can.append("range")
        if role in ("AXScrollArea",):
            can.append("scroll")
        return {"role": role, "name": _text(name), "value": "" if isinstance(value, bool) else _text(value)[:200],
                "rect": _rect(el), "can": can, "enabled": _ax(el, "AXEnabled") is not False}

    def _root(self, window, root_ref):
        if root_ref:
            return self.element(root_ref), self.ref_win.get(root_ref)
        wid = self.resolve_window(window)
        el, _ = self._ax_window(wid)
        return el, wid

    def _walk(self, el, depth, maxn, out, d=0):
        if len(out) >= maxn or d > depth:
            return
        out.append((d, el))
        for c in _ax(el, "AXChildren") or []:
            if len(out) >= maxn:
                return
            self._walk(c, depth, maxn, out, d + 1)

    def tree(self, window="", depth=6, max_nodes=400, only_interactive=False, root_ref=None):
        root, wid = self._root(window, root_ref)
        nodes = []
        self._walk(root, depth, max_nodes * 3 if only_interactive else max_nodes, nodes)
        lines = []
        for d, el in nodes:
            i = self._info(el)
            if only_interactive and i["role"] not in INTERACTIVE and not i["can"]:
                continue
            ref = self._ref(el, wid)
            s = f"{'  ' * d}[{ref}] {i['role'][2:]} '{i['name'][:80]}'"
            if i["value"]:
                s += f" value='{i['value'][:80]}'"
            if i["can"]:
                s += f" can={i['can']}"
            if i["rect"]:
                s += f" rect={i['rect']}"
            if not i["enabled"]:
                s += " disabled=True"
            lines.append(s)
            if len(lines) >= max_nodes:
                break
        return "\n".join(lines)

    def find(self, window="", name="", type="", automation_id="", root_ref=None, limit=30, exact=False):
        root, wid = self._root(window, root_ref)
        nodes = []
        self._walk(root, 40, 5000, nodes)
        want_role = ROLE_TYPES.get(type, ("AX" + type) if type and not type.startswith("AX") else type)
        res = []
        for _, el in nodes:
            i = self._info(el)
            if want_role and i["role"] != want_role:
                continue
            if automation_id and (_ax(el, "AXIdentifier") or "") != automation_id:
                continue
            if name:
                hay = (i["name"], i["value"])
                if exact and name not in hay:
                    continue
                if not exact and not any(name.lower() in (h or "").lower() for h in hay):
                    continue
            res.append({"ref": self._ref(el, wid), "type": i["role"][2:], "name": i["name"], "value": i["value"],
                        "rect": i["rect"], "can": i["can"]})
            if len(res) >= limit:
                break
        return res

    def wait_for(self, window, name, type="", timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            try:
                r = self.find(window, name, type, limit=1)
                if r:
                    return r[0]
            except ValueError:
                pass
            time.sleep(0.3)
        raise TimeoutError(f"{name!r} did not appear")

    # ---------------- ghost cursor ----------------
    def _live(self):
        if self.desktop or os.environ.get("GHOSTDESK_GHOST", "1") == "0":
            return False
        if not ghost_alive():
            start_ghost()
        return ghost_alive()

    def _show(self, x, y, text, click=False, wid=None):
        if not self._live():
            return
        self._parked = None   # the arrow leaves the field it was resting by
        last = getattr(self, "_gpos", None)
        dist = math.dist(last, (x, y)) if last else 400
        wait = min(0.8, max(0.3, 0.22 + dist / 2200))
        extra = {"hwnd": int(wid)} if wid else {}
        if extra:
            self._rec().record(wid, "click" if click else "move", x, y, text, delay=0.45 if click else 0.0)
        emit("move", x=int(x), y=int(y), text=text, dur=wait * 0.9, **extra)
        time.sleep(wait)
        self._gpos = (x, y)
        if click:
            emit("click", x=int(x), y=int(y), dur=0.0, **extra)
            time.sleep(0.12)

    def _rec(self):
        """Replay is Windows-only for now (it lives in the taskbar button): steps are not recorded."""
        class _NoRecorder:
            def record(self, *a, **kw):
                pass
        return _NoRecorder()

    @staticmethod
    def _caret_box(el, index):
        """Text insertion point at `index` as (x, top, height) in screen points, or None."""
        def bounds(i, n):
            rng = AX.AXValueCreate(AX.kAXValueCFRangeType, AX.CFRange(i, n))
            err, v = AX.AXUIElementCopyParameterizedAttributeValue(el, "AXBoundsForRange", rng, None)
            if err or v is None:
                return None
            ok, r = AX.AXValueGetValue(v, AX.kAXValueCGRectType, None)
            return r if ok and r.size.height > 0 else None
        try:
            val = _text(_ax(el, "AXValue"))
            if not val:
                b = _rect(el)
                return (b[0] + 6, b[1] + 6, 16) if b else None
            index = max(0, min(index, len(val)))
            r = bounds(max(0, index - 1), 1)
            if r is None:
                return None
            h = r.size.height
            if index == 0:
                return (r.origin.x, r.origin.y, h)
            if val[index - 1] == "\n":                   # caret sits at the start of the next line
                first = bounds(0, 1) or r
                return (first.origin.x, r.origin.y + h, h)
            return (r.origin.x + r.size.width, r.origin.y, h)
        except Exception:
            return None

    @staticmethod
    def _caret(el, index):
        b = MacBG._caret_box(el, index)
        return (b[0] + 2, b[1] + b[2] * 0.8) if b else None

    @staticmethod
    def _center(el):
        r = _rect(el) or [0, 0, 0, 0]
        return r[0] + r[2] // 2, r[1] + r[3] // 2

    # ---------------- actions ----------------
    def click(self, ref, how="auto"):
        el = self.element(ref)
        i = self._info(el)
        verb = {"AXCheckBox": "Ставлю галочку", "AXRow": "Выбираю", "AXMenuItem": "Открываю меню",
                "AXRadioButton": "Выбираю"}.get(i["role"], "Нажимаю")
        try:
            self._show(*self._center(el), f"{verb} «{i['name']}»" if i["name"] else verb, click=True,
                       wid=self.ref_win.get(ref))
        except Exception:
            pass
        tries = {
            "invoke": lambda: AX.AXUIElementPerformAction(el, "AXPress"),
            "toggle": lambda: AX.AXUIElementPerformAction(el, "AXPress"),
            "select": lambda: AX.AXUIElementSetAttributeValue(el, "AXSelected", True),
            "expand": lambda: AX.AXUIElementPerformAction(el, "AXShowMenu"),
            "default": lambda: AX.AXUIElementPerformAction(el, "AXConfirm"),
            "post": lambda: self.post_click_screen(self.ref_win.get(ref), *self._center(el), show=False),
        }
        order = [how] if how != "auto" else ["invoke", "select", "expand", "default", "post"]
        errs = []
        for k in order:
            try:
                r = tries[k]()
                if r in (None, 0):
                    return f"{k} ok on {ref}"
                errs.append(f"{k}: AX error {r}")
            except Exception as e:
                errs.append(f"{k}: {type(e).__name__}")
        raise RuntimeError("could not activate: " + "; ".join(errs))

    @staticmethod
    def _park_point(el, caret_y=None):
        """Where Claude's arrow rests while the caret types, like a person moves the mouse aside.
        A big text area: the empty right side of its visible part; a one-line field: just under its right end."""
        r = _rect(el)
        if not r or r[2] <= 0 or r[3] <= 0:
            return None
        par = _ax(el, "AXParent")
        if par is not None and _ax(par, "AXRole") == "AXScrollArea":
            v = _rect(par)
            if v:
                x0, y0 = max(r[0], v[0]), max(r[1], v[1])
                x1, y1 = min(r[0] + r[2], v[0] + v[2]), min(r[1] + r[3], v[1] + v[3])
                if x1 > x0 and y1 > y0:
                    r = [x0, y0, x1 - x0, y1 - y0]
        if r[3] > 60:   # its empty right side, level with the line being written
            y = caret_y if caret_y is not None else r[1] + r[3] * 0.25
            y = min(max(y + 6, r[1] + 22), r[1] + r[3] - 26)
            return int(r[0] + r[2] - max(40, r[2] * 0.1)), int(y)
        return int(r[0] + r[2] - min(36, r[2] * 0.2)), int(r[1] + r[3] + 8)

    @staticmethod
    def _field_key(el, wid):
        r = _rect(el)
        return (int(wid or 0), *[int(v) for v in r]) if r else None

    def set_text(self, ref, text, append=False):
        el = self.element(ref)
        if not _settable(el, "AXValue"):
            raise RuntimeError("element accepts no text; try post_text on the window")
        cur = (_text(_ax(el, "AXValue")) if append else "") or ""
        if self._live() and text:
            wid = self.ref_win.get(ref)
            extra = {"hwnd": int(wid)} if wid else {}
            x, y = self._caret(el, len(cur)) or self._center(el)
            key = self._field_key(el, wid)
            if key is None or key != getattr(self, "_parked", None):
                # first time in this field: one click where typing starts, then the arrow is moved
                # aside and stays there; more text in the same field needs no new click
                self._show(x, y, f"Пишу: {text[:80]}", click=True, wid=wid)
                park = self._park_point(el, y)
                if park:
                    emit("move", x=park[0], y=park[1], text="", dur=0.55, **extra)
                    self._gpos = park
                self._parked = key
            step = min(0.06, 4.0 / max(1, len(text)))
            for k in range(0, len(text) + 1):
                if k:
                    AX.AXUIElementSetAttributeValue(el, "AXValue", cur + text[:k])
                b = self._caret_box(el, len(cur) + k)
                if b:
                    emit("caret", x=round(b[0], 1), y=round(b[1], 1), h=round(b[2], 1), **extra)
                time.sleep(step)
            if self.ref_win.get(ref):
                self._rec().record(self.ref_win[ref], "typed", x, y, text, delay=0.15)
            return "value set (typed visibly)"
        err = AX.AXUIElementSetAttributeValue(el, "AXValue", cur + text)
        if err:
            raise RuntimeError(f"AX error {err}")
        return "value set"

    def read_text(self, ref=None, window=None, max_chars=20000):
        if ref:
            el = self.element(ref)
            return _text(_ax(el, "AXValue")) or _text(_ax(el, "AXTitle")) or _text(_ax(el, "AXDescription"))
        root, _ = self._root(window, None)
        nodes = []
        self._walk(root, 40, 6000, nodes)
        parts, total, seen = [], 0, set()
        for _, el in nodes:
            for t in (_ax(el, "AXTitle"), _ax(el, "AXValue"), _ax(el, "AXDescription")):
                t = _text(t).strip() if not isinstance(t, bool) else ""
                if t and t not in seen:
                    seen.add(t)
                    parts.append(t)
                    total += len(t)
            if total > max_chars:
                break
        return "\n".join(parts)[:max_chars]

    def scroll(self, ref, direction="down", amount=3):
        el = self.element(ref)
        bar = _ax(el, "AXVerticalScrollBar" if direction in ("down", "up", "page_down", "page_up")
                  else "AXHorizontalScrollBar")
        if bar is not None:
            v = float(_ax(bar, "AXValue") or 0)
            d = 0.1 * amount * (1 if direction in ("down", "right", "page_down") else -1)
            if "page" in direction:
                d *= 3
            AX.AXUIElementSetAttributeValue(bar, "AXValue", max(0.0, min(1.0, v + d)))
            return f"scrolled {direction}"
        AX.AXUIElementPerformAction(el, "AXScrollToVisible")
        return "scrolled into view"

    def set_range(self, ref, value):
        el = self.element(ref)
        err = AX.AXUIElementSetAttributeValue(el, "AXValue", value)
        return "ok" if not err else f"AX error {err}"

    # ---------------- posted input (no real mouse / keyboard) ----------------
    def post_click_screen(self, wid, sx, sy, button="left", double=False, show=True):
        info = self._win_info(wid)
        if show:
            self._show(sx, sy, "Нажимаю", click=True, wid=wid)
        down, up, btn = {"left": (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, 0),
                         "right": (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, 1)}[button]
        for k in range(2 if double else 1):
            for t in (down, up):
                e = Quartz.CGEventCreateMouseEvent(None, t, Quartz.CGPoint(sx, sy), btn)
                Quartz.CGEventSetIntegerValueField(e, Quartz.kCGMouseEventClickState, k + 1)
                Quartz.CGEventSetIntegerValueField(e, Quartz.kCGMouseEventWindowUnderMousePointer, int(wid))
                Quartz.CGEventSetIntegerValueField(
                    e, Quartz.kCGMouseEventWindowUnderMousePointerThatCanHandleThisEvent, int(wid))
                Quartz.CGEventPostToPid(info["pid"], e)
                time.sleep(0.03)
        return f"posted {button} click at {sx},{sy}"

    def post_click(self, window, x, y, button="left", double=False):
        wid = self.resolve_window(window)
        r = self._win_info(wid)["rect"]
        return self.post_click_screen(wid, r[0] + x, r[1] + y, button, double)

    def post_wheel(self, window, x, y, clicks=-3):
        wid = self.resolve_window(window)
        info = self._win_info(wid)
        e = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, int(clicks))
        Quartz.CGEventSetLocation(e, Quartz.CGPoint(info["rect"][0] + x, info["rect"][1] + y))
        Quartz.CGEventPostToPid(info["pid"], e)
        return "wheel posted"

    def post_text(self, window, text):
        wid = self.resolve_window(window)
        info = self._win_info(wid)
        live = self._live()
        if live:
            emit("type", hwnd=int(wid), text=text[:80])
        step = min(0.06, 4.0 / max(1, len(text)))
        for ch in text:
            if ch == "\n":
                self._key(info["pid"], 36, 0)
            else:
                for down in (True, False):
                    e = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                    Quartz.CGEventKeyboardSetUnicodeString(e, len(ch), ch)
                    Quartz.CGEventPostToPid(info["pid"], e)
            time.sleep(step if live else 0.005)
        if live:
            self._rec().record(wid, "typed", None, None, text, delay=0.2)
        return f"posted {len(text)} chars to window {wid}"

    KEYS = {"enter": 36, "return": 36, "tab": 48, "space": 49, "backspace": 51, "delete": 117, "esc": 53,
            "escape": 53, "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119,
            "pageup": 116, "pagedown": 121, **{f"f{i}": c for i, c in zip(range(1, 13),
                                                                           (122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111))}}
    LETTERS = dict(zip("asdfhgzxcv bqweryt123465=97-80]ou[ip lj'k;\\,/nm.", range(0, 48)))
    MODS = {"cmd": Quartz.kCGEventFlagMaskCommand, "command": Quartz.kCGEventFlagMaskCommand,
            "ctrl": Quartz.kCGEventFlagMaskControl, "alt": Quartz.kCGEventFlagMaskAlternate,
            "option": Quartz.kCGEventFlagMaskAlternate, "shift": Quartz.kCGEventFlagMaskShift}

    def _key(self, pid, code, flags):
        for down in (True, False):
            e = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(e, flags)
            Quartz.CGEventPostToPid(pid, e)
            time.sleep(0.02)

    def post_keys(self, window, keys):
        """'cmd+s', 'enter', 'tab tab', 'ctrl+a'. On a Mac 'ctrl+s' style shortcuts usually mean cmd+s."""
        wid = self.resolve_window(window)
        pid = self._win_info(wid)["pid"]
        for combo in keys.split():
            parts = combo.lower().split("+")
            flags = 0
            for m in parts[:-1]:
                flags |= self.MODS[m]
            k = parts[-1]
            code = self.KEYS.get(k, self.LETTERS.get(k))
            if code is None:
                raise ValueError(f"unknown key {k}")
            self._key(pid, code, flags)
        if self._live():
            self._rec().record(wid, "keys", None, None, keys, delay=0.35)
        return f"posted {keys}"

    # ---------------- pixels ----------------
    def _grab_pil(self, wid, w=None, h=None):
        from PIL import Image
        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            subprocess.run(["screencapture", "-x", "-o", f"-l{int(wid)}", path], check=True, capture_output=True)
            return Image.open(path).convert("RGB")
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def snapshot(self, window, ref=None, max_side=1400):
        import io
        from PIL import Image
        wid = self.resolve_window(window) if window else self.ref_win.get(ref)
        info = self._win_info(wid)
        img = self._grab_pil(wid)
        # screencapture gives Retina pixels: map to points so coordinates match the window
        sx = img.width / max(1, info["rect"][2])
        if ref:
            r = _rect(self.element(ref))
            l, t = info["rect"][0], info["rect"][1]
            img = img.crop(tuple(int(v * sx) for v in (r[0] - l, r[1] - t, r[0] - l + r[2], r[1] - t + r[3])))
        scale = 1.0 / sx
        if max(img.size) * scale > max_side:
            scale = max_side / max(img.size)
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue(), scale * sx, (info["rect"][2], info["rect"][3])

    def clipboard(self, text=None):
        pb = AppKit.NSPasteboard.generalPasteboard()
        if text is None:
            return pb.stringForType_(AppKit.NSPasteboardTypeString) or ""
        pb.clearContents()
        pb.setString_forType_(text, AppKit.NSPasteboardTypeString)
        return "clipboard set"
