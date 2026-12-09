"""WinBG core: control Windows apps in the background, without moving the mouse,
typing on the real keyboard or stealing focus.

Layers, from best to worst:
  1. UI Automation patterns (Invoke, Value, Toggle, Expand, Select, Scroll, Text) -
     the app does the action itself, the cursor and focus are untouched.
  2. LegacyIAccessible DoDefaultAction / SetValue - for old Win32 controls.
  3. PostMessage of mouse/keyboard messages straight into the window's queue -
     for canvases and games that have no accessibility tree.
Screenshots come from PrintWindow, so a window behind others is captured as-is.
"""
import ctypes
import ctypes.wintypes as wt
import io
import math
import os
import re
import subprocess
import time

import comtypes
import comtypes.client
import win32api
import win32clipboard
import win32con
import win32gui
import win32process
import win32ui
from PIL import Image

comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as UIA  # noqa: E402

user32 = ctypes.windll.user32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

CONTROL_TYPES = {
    50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit",
    50005: "Hyperlink", 50006: "Image", 50007: "ListItem", 50008: "List", 50009: "Menu",
    50010: "MenuBar", 50011: "MenuItem", 50012: "ProgressBar", 50013: "RadioButton",
    50014: "ScrollBar", 50015: "Slider", 50016: "Spinner", 50017: "StatusBar", 50018: "Tab",
    50019: "TabItem", 50020: "Text", 50021: "ToolBar", 50022: "ToolTip", 50023: "Tree",
    50024: "TreeItem", 50025: "Custom", 50026: "Group", 50027: "Thumb", 50028: "DataGrid",
    50029: "DataItem", 50030: "Document", 50031: "SplitButton", 50032: "Window", 50033: "Pane",
    50034: "Header", 50035: "HeaderItem", 50036: "Table", 50037: "TitleBar", 50038: "Separator",
    50039: "SemanticZoom", 50040: "AppBar",
}
INTERACTIVE = {"Button", "CheckBox", "ComboBox", "Edit", "Hyperlink", "ListItem", "MenuItem",
               "RadioButton", "Slider", "Spinner", "TabItem", "TreeItem", "SplitButton",
               "DataItem", "Document", "HeaderItem"}

P_INVOKE, P_SELECTION, P_VALUE, P_RANGE, P_SCROLL, P_EXPAND = 10000, 10001, 10002, 10003, 10004, 10005
P_WINDOW, P_SELITEM, P_TEXT, P_TOGGLE, P_SCROLLITEM, P_LEGACY = 10009, 10010, 10014, 10015, 10017, 10018
PATTERN_NAMES = {P_INVOKE: "invoke", P_VALUE: "value", P_RANGE: "range", P_SCROLL: "scroll",
                 P_EXPAND: "expand", P_SELITEM: "select", P_TEXT: "text", P_TOGGLE: "toggle"}

PROP = dict(name=30005, ctype=30003, aid=30011, cls=30012, rect=30001, enabled=30010,
            offscreen=30022, hwnd=30020)


HIDDEN_DESKTOP = "GhostDesk"

# ---- live viewer link (viewer.py shows the hidden desktop on the user's screen) ----
import json  # noqa: E402

EV_DIR = os.path.join(os.environ.get("LOCALAPPDATA", "."), "GhostDesk")
EV_FILE = os.path.join(EV_DIR, "events.jsonl")
VIEWER_ALIVE = os.path.join(EV_DIR, "viewer.alive")
HERE = os.path.dirname(os.path.abspath(__file__))
os.makedirs(EV_DIR, exist_ok=True)


def viewer_alive():
    try:
        return time.time() - os.path.getmtime(VIEWER_ALIVE) < 3
    except OSError:
        return False


def emit(kind, **data):
    data.update(kind=kind, ts=time.time())
    try:
        if os.path.exists(EV_FILE) and os.path.getsize(EV_FILE) > 2_000_000:
            open(EV_FILE, "w").close()
        with open(EV_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False) + "\n")
    except OSError:
        pass


GHOST_ALIVE = os.path.join(EV_DIR, "ghost.alive")


def user_in_fullscreen():
    """True when the user's foreground window covers its whole monitor (a game, a video)."""
    fg = win32gui.GetForegroundWindow()
    if not fg or win32gui.GetClassName(fg) in ("Progman", "WorkerW", "Shell_TrayWnd"):
        return False
    try:
        mon = win32api.GetMonitorInfo(win32api.MonitorFromWindow(fg, 2))["Monitor"]
        return tuple(win32gui.GetWindowRect(fg)) == tuple(mon)
    except Exception:
        return False


def ghost_alive():
    try:
        return time.time() - os.path.getmtime(GHOST_ALIVE) < 3
    except OSError:
        return False


def _start_helper(script, alive, wait, exe="pythonw.exe"):
    if alive():
        return "already running"
    pyw = os.path.join(os.path.dirname(os.sys.executable), exe)
    if not os.path.exists(pyw):
        pyw = os.path.join(os.path.dirname(os.sys.executable), "pythonw.exe")
    si = win32process.STARTUPINFO()
    si.lpDesktop = "WinSta0\\Default"
    win32process.CreateProcess(None, f'"{pyw}" "{os.path.join(HERE, script)}"',
                               None, None, False, 0, None, HERE, si)
    end = time.time() + wait
    while time.time() < end and not alive():
        time.sleep(0.1)
    return "started" if alive() else "did not start"


def start_viewer(wait=4.0):
    """Open the live viewer of the hidden desktop on the user's screen (once)."""
    return "viewer " + _start_helper("viewer.py", viewer_alive, wait)


def start_ghost(wait=4.0):
    """Start Claude's orange ghost cursor process (invisible until Claude acts in a window)."""
    # ClaudeWhere.exe (make_exe.py) = pythonw under its own name, so Windows lists the
    # taskbar button as «Показать, где Claude», not «Python».
    exe = os.path.join(os.path.dirname(os.sys.executable), "ClaudeWhere.exe")
    if not os.path.exists(exe) and not ghost_alive():
        try:
            import make_exe
            make_exe.build()
        except Exception:
            pass  # falls back to pythonw (listed as "Python")
    return "ghost cursor " + _start_helper("ghost.py", ghost_alive, wait, "ClaudeWhere.exe")


def _grab(hwnd, w, h):
    hdc = win32gui.GetWindowDC(hwnd)
    mdc = win32ui.CreateDCFromHandle(hdc)
    sdc = mdc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mdc, w, h)
    sdc.SelectObject(bmp)
    user32.PrintWindow(hwnd, sdc.GetSafeHdc(), 2)  # PW_RENDERFULLCONTENT
    img = Image.frombuffer("RGB", (w, h), bmp.GetBitmapBits(True), "raw", "BGRX", 0, 1)
    win32gui.DeleteObject(bmp.GetHandle())
    sdc.DeleteDC()
    mdc.DeleteDC()
    win32gui.ReleaseDC(hwnd, hdc)
    return img


SHELL_CLASSES = {"Shell_TrayWnd", "XamlExplorerHostIslandWindow", "ForegroundStaging",
                 "MultitaskingViewFrame", "TaskSwitcherWnd", "Windows.UI.Core.CoreWindow", ""}
TAB_APPS = {"notepad.exe", "wt.exe", "windowsterminal.exe"}   # a second start becomes a tab of the first


def guard_focus():
    """Before starting a program: nothing may take the user's focus. Programs started from the
    Claude app inherit its right to come forward (Chrome uses it), so the foreground is locked
    until the new windows are put behind. Returns the user's window to give focus back to."""
    prev = win32gui.GetForegroundWindow()
    user32.LockSetForegroundWindow(1)          # LSFW_LOCK
    return prev


def release_focus(prev, mine):
    """After the program's windows are behind the user's: unlock, and if one of them got the
    focus anyway, hand it straight back to the user's window."""
    user32.LockSetForegroundWindow(2)          # LSFW_UNLOCK
    try:
        if prev and win32gui.IsWindow(prev) and win32gui.GetForegroundWindow() in mine:
            user32.SetForegroundWindow(prev)
    except Exception:
        pass


def _si_min():
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 7   # SW_SHOWMINNOACTIVE
    return si


# answers to a permission request in the Claude app: never pressed by Claude
CONFIRM_RE = re.compile(r"(?i)\b(allow|approve|accept|deny|reject|always|yes|no|skip permissions|bypass|"
                        r"разреш\w*|подтверд\w*|одобр\w*|отклон\w*|запрет\w*|всегда|да|нет)\b")


class WinBG:
    def __init__(self, desktop=None, own=False):
        """desktop=None works on the user's visible desktop. desktop='WinBG' works on an invisible
        desktop: programs started there never appear on the user's screen and never take focus.
        UI Automation calls stay on the calling (normal) thread: made from a thread attached to the
        hidden desktop, every action call waits a 2 s timeout. Only painting (PrintWindow) runs on a
        helper thread attached to the hidden desktop."""
        self.desktop = desktop
        # own=True: Claude's own programs, on the user's desktop as ordinary taskbar buttons, opened
        # behind the user's windows and never focused. The user clicks one to watch Claude work.
        self.own = own and not desktop
        self.my_pids, self.my_wins = set(), set()
        if self.own:
            import threading
            threading.Thread(target=self._focus_guard, daemon=True).start()
        self.hdesk = None
        self._desk_pool = None
        if desktop:
            import win32service
            from concurrent.futures import ThreadPoolExecutor
            try:
                self.hdesk = win32service.OpenDesktop(desktop, 0, False, win32con.GENERIC_ALL)
            except Exception:
                self.hdesk = win32service.CreateDesktop(desktop, 0, win32con.GENERIC_ALL, None)
            self._desk_pool = ThreadPoolExecutor(max_workers=1, initializer=self.hdesk.SetThreadDesktop)
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass  # thread already initialised (importing comtypes does it on the main thread)
        try:
            self.uia = comtypes.client.CreateObject(UIA.CUIAutomation8, interface=UIA.IUIAutomation)
        except Exception:
            self.uia = comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)
        self.refs = {}
        self.ref_win = {}
        self.next_ref = 1
        self.cache = self.uia.CreateCacheRequest()
        for p in PROP.values():
            self.cache.AddProperty(p)
        for p in PATTERN_NAMES:
            self.cache.AddProperty(30000 + {P_INVOKE: 31, P_VALUE: 43, P_RANGE: 33, P_SCROLL: 34,
                                            P_EXPAND: 28, P_SELITEM: 36, P_TEXT: 40, P_TOGGLE: 41}[p])

    # ---------------- the Claude app ----------------
    def _claude_guard(self, pid, name=None, raw=False):
        """Claude's own desktop app: only when the user turned it on in the button's menu, only by
        accessibility elements, and never its permission prompts: those are the user's to answer."""
        if self._proc_name(pid).lower() != "claude.exe":
            return
        import settings
        if not settings.get("claude_app", False):
            raise PermissionError("Работа в приложении Claude выключена. Пользователь включает её сам: "
                                  "правый клик по кнопке Claude у часов -> «Работать в приложении Claude».")
        if raw:
            raise PermissionError("В приложении Claude только ui_click / ui_set_text по элементам, "
                                  "без кликов и клавиш по координатам.")
        if name and CONFIRM_RE.search(name):
            raise PermissionError(f"«{name}» - это ответ на запрос разрешения в Claude. "
                                  "Его нажимает только пользователь.")

    def _guard_el(self, el):
        try:
            self._claude_guard(el.CurrentProcessId, el.CurrentName)
        except PermissionError:
            raise
        except Exception:
            pass

    def _guard_win(self, hwnd):
        self._claude_guard(win32process.GetWindowThreadProcessId(win32gui.GetAncestor(hwnd, 2) or hwnd)[1],
                           raw=True)

    # ---------------- windows ----------------
    @staticmethod
    def _proc_name(pid):
        try:
            h = win32api.OpenProcess(0x1000, False, pid)
            path = win32process.GetModuleFileNameEx(h, 0)
            win32api.CloseHandle(h)
            return os.path.basename(path)
        except Exception:
            return "?"

    def list_windows(self, filter_text=""):
        out = []

        def cb(h, _):
            visible = win32gui.IsWindowVisible(h) or win32gui.IsIconic(h)
            # with a filter, also find windows hidden in the tray (e.g. Telegram closed to tray)
            if not visible and not filter_text:
                return True
            title = win32gui.GetWindowText(h)
            if not title or win32gui.GetWindow(h, win32con.GW_OWNER):
                return True
            _, pid = win32process.GetWindowThreadProcessId(h)
            proc = self._proc_name(pid)
            if filter_text and filter_text.lower() not in (title + " " + proc).lower():
                return True
            ex = win32gui.GetWindowLong(h, win32con.GWL_EXSTYLE)
            if ex & win32con.WS_EX_TOOLWINDOW and not (filter_text and visible):
                return True
            if not visible:
                l, t, r, b = win32gui.GetWindowRect(h)
                if r - l < 200 or b - t < 150:
                    return True  # helper / message windows, not real app windows
            out.append({"hwnd": h, "title": title, "process": proc, "pid": pid,
                        "minimized": bool(win32gui.IsIconic(h)),
                        "in_tray": not visible,
                        "foreground": h == win32gui.GetForegroundWindow()})
            return True

        if self.own:
            def mine(h, _):
                try:
                    _, pid = win32process.GetWindowThreadProcessId(h)
                except Exception:
                    return True
                if h in self.my_wins or pid in self.my_pids:
                    cb(h, _)
                return True
            win32gui.EnumWindows(mine, None)
            return out
        if self.hdesk:
            try:
                hs = self.hdesk.EnumDesktopWindows()
            except Exception:  # raises when the desktop has no windows yet
                hs = []
            for h in hs:
                h = int(h)
                if win32gui.GetParent(h) == 0:
                    cb(h, None)
        else:
            win32gui.EnumWindows(cb, None)
        return out

    def resolve_window(self, window):
        """window: hwnd (int / '0x..' / digits) or part of title / process name."""
        if isinstance(window, int):
            return window
        s = str(window).strip()
        if s.lower().startswith("0x"):
            return int(s, 16)
        if s.isdigit():
            return int(s)
        wins = self.list_windows(s)
        if not wins:
            raise ValueError(f"no window matches '{s}'")
        wins.sort(key=lambda w: w["in_tray"])  # prefer windows that are already open
        exact = [w for w in wins if w["title"].lower() == s.lower()]
        return (exact or wins)[0]["hwnd"]

    def window_action(self, window, action, x=None, y=None, w=None, h=None):
        hwnd = self.resolve_window(window)
        a = action.lower()
        if a == "minimize":
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWMINNOACTIVE)
        elif a in ("restore", "show"):
            self.unhide_behind(hwnd)
        elif a == "maximize":
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
        elif a == "close":
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        elif a == "focus":
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
        elif a == "move":
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            win32gui.SetWindowPos(hwnd, 0, x if x is not None else l, y if y is not None else t,
                                  w or (r - l), h or (b - t),
                                  win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
        elif a == "to_back":
            win32gui.SetWindowPos(hwnd, win32con.HWND_BOTTOM, 0, 0, 0, 0,
                                  win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)
        else:
            raise ValueError("action: minimize|restore|maximize|close|focus|move|to_back")
        return f"{a} done for {hwnd:#x}"

    def unhide_behind(self, hwnd):
        """Make a minimized / tray-hidden window workable WITHOUT showing it over the user's
        windows: it is restored at the bottom of the stack and never activated."""
        if win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd):
            return "already open"
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE
        win32gui.SetWindowPos(hwnd, win32con.HWND_BOTTOM, 0, 0, 0, 0, flags)
        win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
        win32gui.SetWindowPos(hwnd, win32con.HWND_BOTTOM, 0, 0, 0, 0, flags)
        return "restored behind the user's windows"

    @staticmethod
    def _top_windows():
        out = set()

        def cb(h, _):
            if (win32gui.IsWindowVisible(h) or win32gui.IsIconic(h)) and win32gui.GetWindowText(h)                     and not win32gui.GetWindow(h, win32con.GW_OWNER):
                out.add(h)
            return True
        win32gui.EnumWindows(cb, None)
        return out

    def adopt(self, pid, wait=10.0, before=None, name=""):
        """Claude's program: its windows go behind the user's windows (taskbar button only, no
        focus) and are listed as Claude's own."""
        self.my_pids.add(pid)
        before = before if before is not None else set()
        end, found = time.time() + wait, []
        while time.time() < end:
            for h in self._top_windows() - before:
                if h in self.my_wins:
                    continue
                try:
                    _, wp = win32process.GetWindowThreadProcessId(h)
                except Exception:
                    continue
                # a launcher may hand over to another process (Store apps: ApplicationFrameHost);
                # a new window of the same program counts too, a window of anything else does not
                other = self._proc_name(wp).lower()
                if wp in self.my_pids or (name and other in (name, "applicationframehost.exe")):
                    self.my_wins.add(h)
                    self.my_pids.add(wp)
                    found.append(h)
                    self.put_behind(h)
            if found:
                time.sleep(0.6)           # the first window may be followed by its real one
                for h in self._top_windows() - before - self.my_wins:
                    _, wp = win32process.GetWindowThreadProcessId(h)
                    if wp in self.my_pids:
                        self.my_wins.add(h)
                        found.append(h)
                        self.put_behind(h)
                return found
            time.sleep(0.03)
        return found

    def _mine(self, h):
        if not h:
            return False
        if h in self.my_wins:
            return True
        try:
            return win32process.GetWindowThreadProcessId(h)[1] in self.my_pids
        except Exception:
            return False

    def _focus_guard(self):
        """Claude's windows never take the focus by themselves (Chrome likes to). If one becomes
        the active window with no click or key press from the user just before, the user's window
        gets the focus straight back. A click on its taskbar button is the user's choice: allowed."""
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]
        li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        user_fg, chosen = None, set()     # chosen: Claude's windows the user went to themselves
        while True:
            try:
                fg = win32gui.GetForegroundWindow()
                if fg and not self._mine(fg):
                    chosen.clear()
                    if win32gui.IsWindowVisible(fg) and win32gui.GetWindowText(fg) \
                            and win32gui.GetClassName(fg) not in SHELL_CLASSES:
                        user_fg = fg      # the user's own window, the one to give the focus back to
                elif fg and fg not in chosen:
                    user32.GetLastInputInfo(ctypes.byref(li))
                    idle_ms = (ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF
                    if idle_ms < 400:
                        chosen.add(fg)    # a click / key press of the user brought it: let them watch
                    elif user_fg and win32gui.IsWindow(user_fg):
                        self._give_back(user_fg, fg)
                        win32gui.SetWindowPos(fg, win32con.HWND_BOTTOM, 0, 0, 0, 0,
                                              win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                                              | win32con.SWP_NOACTIVATE)
            except Exception:
                pass
            time.sleep(0.015)

    def put_behind(self, hwnd):
        """Claude's window: open (so it paints and can be worked in) but under all the user's
        windows, never active; its taskbar button is how the user gets to it."""
        if win32gui.IsIconic(hwnd) or not win32gui.IsWindowVisible(hwnd):
            return self.unhide_behind(hwnd)
        win32gui.SetWindowPos(hwnd, win32con.HWND_BOTTOM, 0, 0, 0, 0,
                              win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)

    def _launch_own(self, target, args, cwd):
        if target.split(":")[0] in ("http", "https"):
            raise RuntimeError("web pages go to Claude's own Chrome: use chrome_open(url)")
        if os.path.splitext(target)[1].lower() not in (".exe", ".com", ".bat", ".cmd", "")                 and os.path.exists(target):
            try:   # a document: start the program it opens with
                exe = win32api.FindExecutable(target)[1]
                if exe and os.path.exists(exe):
                    target, args = exe, f'"{os.path.abspath(target)}" {args}'.strip()
            except Exception:
                pass
        name = os.path.basename(target).lower()
        name = name if name.endswith(".exe") else name + ".exe"
        if name in TAB_APPS and any(w["process"].lower() == name for w in WinBG().list_windows(name[:-4])):
            raise RuntimeError(f"the user has {name} open: a new one would become a tab in THEIR "
                               "window. Write the file directly instead, or ask the user")
        before = self._top_windows()
        prev = guard_focus()
        try:
            return self._start_own(target, args, cwd, before, name)
        finally:
            release_focus(prev, self.my_wins)

    def _start_own(self, target, args, cwd, before, name):
        si = win32process.STARTUPINFO()
        si.dwFlags = win32con.STARTF_USESHOWWINDOW
        si.wShowWindow = win32con.SW_SHOWMINNOACTIVE   # straight to the taskbar, never on top
        si.lpDesktop = r"WinSta0\Default"
        cmd = f'"{target}" {args}'.strip()
        try:
            _, _, pid, _ = win32process.CreateProcess(None, cmd, None, None, False, 0, None, cwd, si)
        except Exception:
            # a name on PATH / an app alias
            p = subprocess.Popen(cmd, startupinfo=_si_min(), cwd=cwd, shell=False)
            pid = p.pid
        wins = self.adopt(pid, before=before, name=name)
        if not wins:
            return (f"started pid {pid}, but no window of it appeared (it may have handed over to a "
                    "copy that was already running)")
        return (f"started pid {pid}: window {wins[0]} «{win32gui.GetWindowText(wins[0])}» is on the user's "
                "taskbar behind their windows; they can click it to watch")

    def launch(self, target, args="", background=True, cwd=None):
        """Start a program, file or URI. background=True starts it without taking focus."""
        if self.own:
            return self._launch_own(target, args, cwd)
        if self.hdesk:
            if os.environ.get("GHOSTDESK_VIEWER", "0") == "1":
                start_viewer()
            self._say(f"Запускаю {os.path.basename(target)}")
            if os.path.splitext(target)[1].lower() not in (".exe", ".com", ".bat", ".cmd", "") \
                    and os.path.exists(target):
                # a document: start the program it opens with, on the hidden desktop
                try:
                    exe = win32api.FindExecutable(target)[1]
                    if exe and os.path.exists(exe):
                        target, args = exe, f'"{os.path.abspath(target)}" {args}'.strip()
                except Exception:
                    pass
            si = win32process.STARTUPINFO()
            si.lpDesktop = "WinSta0\\" + self.desktop
            cmd = f'"{target}" {args}'.strip()
            _, _, pid, _ = win32process.CreateProcess(None, cmd, None, None, False, 0, None, cwd, si)
            return f"started pid {pid} on the hidden desktop '{self.desktop}'"
        if target.split(":")[0] in ("http", "https", "roblox", "ms-settings", "mailto", "tg", "steam") \
                or (not args and os.path.splitext(target)[1].lower() not in (".exe", ".bat", ".cmd", "")):
            os.startfile(target)
            return f"opened {target}"
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        # SW_SHOWNOACTIVATE; if the user is in a fullscreen game, start minimized so nothing pops up
        si.wShowWindow = 7 if user_in_fullscreen() else (4 if background else 1)
        cmd = f'"{target}" {args}'.strip()
        p = subprocess.Popen(cmd, startupinfo=si, cwd=cwd, shell=False)
        return f"started pid {p.pid}"

    # ---------------- UIA tree ----------------
    def _ref(self, el, win=None):
        r = f"{'h' if (self.desktop or self.own) else 'e'}{self.next_ref}"
        self.next_ref += 1
        self.refs[r] = el
        self.ref_win[r] = win  # top-level window the element lives in (for the ghost cursor)
        if len(self.refs) > 20000:
            for k in list(self.refs)[:10000]:
                del self.refs[k]
                self.ref_win.pop(k, None)
        return r

    def _root(self, window, root_ref):
        if root_ref:
            return self.element(root_ref), self.ref_win.get(root_ref)
        hwnd = self.resolve_window(window)
        return self.uia.ElementFromHandle(hwnd), win32gui.GetAncestor(hwnd, 2) or hwnd

    def element(self, ref):
        if ref not in self.refs:
            raise ValueError(f"unknown ref {ref}; call ui_tree or ui_find again")
        return self.refs[ref]

    def _info(self, el, cached=True):
        g = el.GetCachedPropertyValue if cached else el.GetCurrentPropertyValue
        ct = CONTROL_TYPES.get(g(PROP["ctype"]), str(g(PROP["ctype"])))
        name = g(PROP["name"]) or ""
        aid = g(PROP["aid"]) or ""
        rect = g(PROP["rect"])
        pats = []
        if cached:
            for pid, pname in PATTERN_NAMES.items():
                avail = {P_INVOKE: 30031, P_VALUE: 30043, P_RANGE: 30033, P_SCROLL: 30034,
                         P_EXPAND: 30028, P_SELITEM: 30036, P_TEXT: 30040, P_TOGGLE: 30041}[pid]
                try:
                    if el.GetCachedPropertyValue(avail):
                        pats.append(pname)
                except Exception:
                    pass
        value = ""
        if "value" in pats:
            try:
                value = el.GetCurrentPropertyValue(30045) or ""
            except Exception:
                pass
        d = {"type": ct, "name": name[:200]}
        if aid:
            d["id"] = aid[:80]
        if value and value != name:
            d["value"] = str(value)[:300]
        if pats:
            d["can"] = pats
        if rect:
            d["rect"] = [int(v) for v in rect[:4]]  # screen x, y, width, height
        if not g(PROP["enabled"]):
            d["disabled"] = True
        return d

    def tree(self, window, depth=6, max_nodes=400, only_interactive=False, root_ref=None):
        root, win = self._root(window, root_ref)
        root = root.BuildUpdatedCache(self.cache)
        walker = self.uia.ControlViewWalker
        lines = []
        count = [0]

        def walk(el, d):
            if count[0] >= max_nodes:
                return
            info = self._info(el)
            show = not only_interactive or info["type"] in INTERACTIVE or info.get("can")
            if show:
                count[0] += 1
                ref = self._ref(el, win)
                extra = "".join(f" {k}={v!r}" for k, v in info.items() if k not in ("type", "name"))
                lines.append(f"{'  ' * d}[{ref}] {info['type']} {info['name']!r}{extra}")
            if d >= depth:
                return
            try:
                ch = walker.GetFirstChildElementBuildCache(el, self.cache)
            except Exception:
                ch = None
            while ch and count[0] < max_nodes:
                walk(ch, d + 1 if show else d)
                try:
                    ch = walker.GetNextSiblingElementBuildCache(ch, self.cache)
                except Exception:
                    break

        walk(root, 0)
        if count[0] >= max_nodes:
            lines.append(f"... stopped at {max_nodes} nodes; raise max_nodes or use ui_find")
        return "\n".join(lines)

    def find(self, window, name="", type="", automation_id="", root_ref=None, limit=30, exact=False):
        root, win = self._root(window, root_ref)
        found = root.FindAllBuildCache(UIA.TreeScope_Descendants, self.uia.CreateTrueCondition(), self.cache)
        out = []
        for i in range(found.Length):
            el = found.GetElement(i)
            try:
                info = self._info(el)
            except comtypes.COMError:
                continue  # element vanished while the app was redrawing
            if type and info["type"].lower() != type.lower():
                continue
            if automation_id and info.get("id", "") != automation_id:
                continue
            if name:
                hay = (info["name"] + " " + info.get("value", "")).lower()
                if (exact and info["name"].lower() != name.lower()) or (not exact and name.lower() not in hay):
                    continue
            info["ref"] = self._ref(el, win)
            out.append(info)
            if len(out) >= limit:
                break
        return out

    # ---------------- actions on elements ----------------
    def _pattern(self, el, pid, iface):
        p = el.GetCurrentPattern(pid)
        if not p:
            return None
        return p.QueryInterface(iface)

    # ---------------- what the viewer shows ----------------
    def _live(self):
        """True when someone can watch: the viewer (hidden desktop) or the ghost cursor (user's
        desktop, started on demand). Watched actions are paced so the user can follow them."""
        if self.desktop:
            return viewer_alive()
        if os.environ.get("GHOSTDESK_GHOST", "1") == "0":
            return False
        if not ghost_alive():
            start_ghost()
        return ghost_alive()

    def _say(self, text):
        if self.desktop and viewer_alive():
            emit("status", text=text)

    def _show(self, x, y, text, click=False, hwnd=None):
        """Glide the cursor (ghost on the user's desktop, or the viewer's) to screen point (x, y),
        then optionally show a click. Every step is also recorded for the replay, watched or not,
        in the user's windows and in Claude's hidden ones."""
        if hwnd:  # the window as it is before this step, for the replay
            self._rec().record(hwnd, "click" if click else "move", x, y, text, delay=0.45 if click else 0.0)
        if not self._live():
            return
        self._parked = None   # the arrow leaves the field it was resting by
        last = getattr(self, "_gpos", None)
        dist = math.dist(last, (x, y)) if last else 400
        wait = min(0.8, max(0.3, 0.22 + dist / 2200))
        extra = {"hwnd": int(hwnd)} if (hwnd and not self.desktop) else {}
        emit("move", x=int(x), y=int(y), text=text, dur=wait * 0.9, **extra)
        time.sleep(wait)
        self._gpos = (x, y)
        if click:
            emit("click", x=int(x), y=int(y), dur=0.0, **extra)
            time.sleep(0.12)

    def _rec(self):
        """Replay recorder for the user's windows (one per WinBG)."""
        if getattr(self, "_recorder", None) is None:
            from replay import Recorder
            self._recorder = Recorder(_grab, self.hdesk, bool(self.desktop))
        return self._recorder

    def _caret_box(self, el, index):
        """(x, top, height) in screen pixels of a text caret placed before character `index`, from
        the element's own UI Automation text ranges. After a line break: start of the next line."""
        try:
            tp = self._pattern(el, P_TEXT, UIA.IUIAutomationTextPattern)
            if not tp:
                return None
            doc = tp.DocumentRange
            text = doc.GetText(-1) or ""
            if index is None or index > len(text):
                index = len(text)                           # the end (apps may turn "\r\n" into "\r")
            first = doc.Clone()
            first.MoveEndpointByRange(1, first, 0)          # End -> Start: empty range at the start
            first.ExpandToEnclosingUnit(0)                  # the first character
            fb = list(first.GetBoundingRectangles() or [])
            r0 = el.CurrentBoundingRectangle
            left = fb[0] if fb else r0.left + 6
            if index <= 0 or not text:
                if fb:
                    return left, fb[1], fb[3]
                return left, r0.top + 6, 18.0
            # line breaks have no box: step back to the last visible character, count the breaks
            k, breaks = index - 1, 0
            while k >= 0 and text[k] in "\r\n":
                if text[k] == "\n" or not (k + 1 < len(text) and text[k + 1] == "\n"):
                    breaks += 1
                k -= 1
            if k < 0:
                if not fb:
                    return None
                return left, fb[1] + fb[3] * breaks, fb[3]
            r = doc.Clone()
            r.MoveEndpointByRange(1, r, 0)
            r.Move(0, k)                                    # onto the last visible character
            r.ExpandToEnclosingUnit(0)
            b = list(r.GetBoundingRectangles() or [])
            if not b:
                return None
            x, top, w, h = b[-4], b[-3], b[-2], b[-1]
            if breaks:
                return left, top + h * breaks, h
            return x + w, top, h
        except Exception:
            return None

    def _caret(self, el, index):
        b = self._caret_box(el, index)
        return (b[0] + 2, b[1] + b[2] * 0.8) if b else None

    @staticmethod
    def _center(el):
        r = el.CurrentBoundingRectangle
        return (r.left + r.right) // 2, (r.top + r.bottom) // 2

    def click(self, ref, how="auto"):
        """Activate an element by its own accessibility API: no cursor movement."""
        el = self.element(ref)
        self._guard_el(el)
        if self._live():
            try:
                name = el.CurrentName
                ctype = CONTROL_TYPES.get(el.CurrentControlType, "")
                verb = {"CheckBox": "Ставлю галочку", "RadioButton": "Выбираю", "ListItem": "Выбираю",
                        "TabItem": "Открываю вкладку", "MenuItem": "Открываю меню"}.get(ctype, "Нажимаю")
                self._show(*self._center(el), f"{verb} «{name}»" if name else verb, click=True,
                           hwnd=self.ref_win.get(ref))
            except Exception:
                pass
        elif self.ref_win.get(ref):
            try:   # nobody watching: still keep it for the replay
                name = el.CurrentName
                self._rec().record(self.ref_win[ref], "click", *self._center(el),
                                   f"Нажимаю «{name}»" if name else "Нажимаю", delay=0.45)
            except Exception:
                pass
        tries = {
            "invoke": lambda: self._pattern(el, P_INVOKE, UIA.IUIAutomationInvokePattern).Invoke(),
            "toggle": lambda: self._pattern(el, P_TOGGLE, UIA.IUIAutomationTogglePattern).Toggle(),
            "select": lambda: self._pattern(el, P_SELITEM, UIA.IUIAutomationSelectionItemPattern).Select(),
            "expand": lambda: self._expand(el),
            "default": lambda: self._pattern(el, P_LEGACY, UIA.IUIAutomationLegacyIAccessiblePattern).DoDefaultAction(),
            "post": lambda: self._post_click_el(el, self.ref_win.get(ref)),
        }
        order = [how] if how != "auto" else ["invoke", "toggle", "select", "expand", "default", "post"]
        errs = []
        for k in order:
            try:
                tries[k]()
                return f"{k} ok on {ref}"
            except Exception as e:
                errs.append(f"{k}: {type(e).__name__}")
        raise RuntimeError("could not activate: " + "; ".join(errs))

    def _expand(self, el):
        p = self._pattern(el, P_EXPAND, UIA.IUIAutomationExpandCollapsePattern)
        if p.CurrentExpandCollapseState == 0:
            p.Expand()
        else:
            p.Collapse()

    def _post_click_el(self, el, win=None):
        r = el.CurrentBoundingRectangle
        cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        # the element's own top window, not WindowFromPoint: that would hit whatever covers it
        hwnd = win or el.CurrentNativeWindowHandle or win32gui.WindowFromPoint((cx, cy))
        self.post_click_screen(hwnd, cx, cy, show=False)

    def _setter(self, el, p):
        """How to put text into a field without its window coming forward.
        UI Automation's SetValue on classic Win32 edit boxes focuses them, and that raises and
        activates their window over whatever the user is doing. Those get WM_SETTEXT instead (plus
        EM_SETMODIFY, so the app still knows there are unsaved changes). Anything else uses
        SetValue, and if its window still jumps to the front it is put straight back."""
        hwnd = 0
        try:
            hwnd = el.CurrentNativeWindowHandle or 0
        except Exception:
            pass
        cls = win32gui.GetClassName(hwnd).lower() if hwnd else ""
        # classic edit boxes only: Win11 Notepad's RichEditD2DPT keeps its own unsaved-state logic
        if cls == "edit" or cls.startswith(("richedit20", "richedit50")) or cls in ("tmemo", "tedit"):
            def put(value):
                win32gui.SendMessage(hwnd, win32con.WM_SETTEXT, 0, value)
                win32gui.SendMessage(hwnd, 0x00B9, 1, 0)        # EM_SETMODIFY: still unsaved
                n = len(value)
                win32gui.SendMessage(hwnd, 0x00B1, n, n)        # EM_SETSEL: caret at the end
            return put
        if self.desktop:
            return p.SetValue

        def put(value):
            fg = win32gui.GetForegroundWindow()
            p.SetValue(value)
            now = win32gui.GetForegroundWindow()
            if fg and now != fg and win32gui.IsWindow(fg):
                self._give_back(fg, now)
        return put

    @staticmethod
    def _give_back(fg, thief):
        """The user's window lost the foreground to ours: put theirs back on top, ours behind it."""
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE
        try:
            win32gui.SetWindowPos(thief, fg, 0, 0, 0, 0, flags)
            cur = win32api.GetCurrentThreadId()
            other = win32process.GetWindowThreadProcessId(thief)[0]
            ctypes.windll.user32.AttachThreadInput(cur, other, True)
            try:
                win32gui.SetForegroundWindow(fg)
            finally:
                ctypes.windll.user32.AttachThreadInput(cur, other, False)
        except Exception:
            pass

    @staticmethod
    def _park_point(el, caret_y=None):
        """Where Claude's arrow rests while the caret types, like a person moves the mouse aside:
        a big text area - its empty right side, level with the line being written; a one-line
        field - just under its right end."""
        try:
            r = el.CurrentBoundingRectangle
            w, h = r.right - r.left, r.bottom - r.top
        except Exception:
            return None
        if w <= 0 or h <= 0:
            return None
        if h > 80:
            y = caret_y if caret_y is not None else r.top + h * 0.25
            y = min(max(y + 6, r.top + 24), r.bottom - 30)
            return int(r.right - max(46, w * 0.1)), int(y)
        return int(r.right - min(40, w * 0.2)), int(r.bottom + 10)

    @staticmethod
    def _field_key(el, hwnd):
        try:
            r = el.CurrentBoundingRectangle
            return (int(hwnd or 0), r.left, r.top, r.right, r.bottom)
        except Exception:
            return None

    def set_text(self, ref, text, append=False):
        el = self.element(ref)
        self._guard_el(el)
        p = self._pattern(el, P_VALUE, UIA.IUIAutomationValuePattern)
        if p and not p.CurrentIsReadOnly:
            cur = (p.CurrentValue if append else "") or ""
            put = self._setter(el, p)
            if self._live() and text:
                # type it letter by letter so the user can watch it appear: the cursor clicks once
                # where the text goes and stays there, Claude's orange caret runs along the text
                hwnd = self.ref_win.get(ref)
                extra = {"hwnd": int(hwnd)} if (hwnd and not self.desktop) else {}
                x, y = self._caret(el, None) or self._center(el)
                key = self._field_key(el, hwnd)
                if key is None or key != getattr(self, "_parked", None):
                    # first time in this field: one click where the text goes, then the arrow is
                    # moved aside and stays there; more text in the same field needs no new click
                    self._show(x, y, f"Пишу: {text[:80]}", click=True, hwnd=hwnd)
                    park = self._park_point(el, y)
                    if park:
                        emit("move", x=park[0], y=park[1], text="", dur=0.55, **extra)
                        self._gpos = park
                    self._parked = key
                step = min(0.06, 4.0 / max(1, len(text)))
                for i in range(0, len(text) + 1):
                    if i:
                        put(cur + text[:i])
                    if extra:
                        b = self._caret_box(el, None)
                        if b:
                            emit("caret", x=round(b[0], 1), y=round(b[1], 1), h=round(b[2], 1), **extra)
                    time.sleep(step)
                if self.ref_win.get(ref):
                    self._rec().record(self.ref_win[ref], "typed", x, y, text, delay=0.15)
                return "value set (typed visibly)"
            put(cur + text)
            if text and self.ref_win.get(ref):
                self._rec().record(self.ref_win[ref], "typed", None, None, text, delay=0.15)
            return "value set"
        try:
            lp = self._pattern(el, P_LEGACY, UIA.IUIAutomationLegacyIAccessiblePattern)
            lp.SetValue(text)
            return "legacy value set"
        except Exception:
            pass
        hwnd = el.CurrentNativeWindowHandle
        if hwnd:
            self.post_text(hwnd, text)
            return "typed via WM_CHAR"
        raise RuntimeError("element accepts no text; try post_keys on the window")

    def read_text(self, ref=None, window=None, max_chars=20000):
        if ref:
            el = self.element(ref)
            tp = self._pattern(el, P_TEXT, UIA.IUIAutomationTextPattern)
            if tp:
                return tp.DocumentRange.GetText(max_chars)
            vp = self._pattern(el, P_VALUE, UIA.IUIAutomationValuePattern)
            if vp:
                return vp.CurrentValue
            return el.CurrentName
        root = self.uia.ElementFromHandle(self.resolve_window(window))
        found = root.FindAllBuildCache(UIA.TreeScope_Descendants, self.uia.CreateTrueCondition(), self.cache)
        parts, seen, total = [], set(), 0
        for i in range(found.Length):
            el = found.GetElement(i)
            info = self._info(el)
            for t in (info["name"], info.get("value", "")):
                t = (t or "").strip()
                if t and t not in seen:
                    seen.add(t)
                    parts.append(t)
                    total += len(t)
            if "text" in info.get("can", []) and info["type"] in ("Document", "Edit"):
                try:
                    t = self._pattern(el, P_TEXT, UIA.IUIAutomationTextPattern).DocumentRange.GetText(max_chars)
                    if t and t not in seen:
                        seen.add(t)
                        parts.append(t)
                        total += len(t)
                except Exception:
                    pass
            if total > max_chars:
                break
        return "\n".join(parts)[:max_chars]

    def scroll(self, ref, direction="down", amount=1):
        el = self.element(ref)
        self._guard_el(el)
        sp = self._pattern(el, P_SCROLL, UIA.IUIAutomationScrollPattern)
        if sp:
            # ScrollAmount: 0 LargeDecrement, 1 SmallDecrement, 2 NoAmount, 3 LargeIncrement, 4 SmallIncrement
            step = 4 if direction in ("down", "right") else 1
            if direction in ("page_down", "page_up"):
                step = 3 if direction == "page_down" else 0
            for _ in range(max(1, int(amount))):
                if direction in ("left", "right"):
                    sp.Scroll(step, 2)
                else:
                    sp.Scroll(2, step)
            return f"scrolled, vertical now {sp.CurrentVerticalScrollPercent:.0f}%"
        si = self._pattern(el, P_SCROLLITEM, UIA.IUIAutomationScrollItemPattern)
        if si:
            si.ScrollIntoView()
            return "scrolled into view"
        raise RuntimeError("not scrollable; use a parent ref or post_wheel")

    def set_range(self, ref, value):
        self._guard_el(self.element(ref))
        p = self._pattern(self.element(ref), P_RANGE, UIA.IUIAutomationRangeValuePattern)
        p.SetValue(float(value))
        return "range set"

    # ---------------- raw messages (no real mouse/keyboard) ----------------
    @staticmethod
    def _deep_child(hwnd, sx, sy):
        cur = hwnd
        while True:
            cx, cy = win32gui.ScreenToClient(cur, (sx, sy))
            ch = user32.ChildWindowFromPointEx(cur, wt.POINT(cx, cy), 1 | 4)  # skip invisible|transparent
            if not ch or ch == cur:
                return cur
            cur = ch

    def post_click_screen(self, hwnd, sx, sy, button="left", double=False, show=True):
        self._guard_win(hwnd)
        if show:
            self._show(sx, sy, {"left": "Кликаю", "right": "Кликаю правой", "middle": "Кликаю колесом"}[button]
                       + (" дважды" if double else ""), click=True, hwnd=win32gui.GetAncestor(hwnd, 2) or hwnd)
        target = self._deep_child(hwnd, sx, sy)
        cx, cy = win32gui.ScreenToClient(target, (sx, sy))
        lp = win32api.MAKELONG(cx & 0xFFFF, cy & 0xFFFF)
        down, up, mk = {"left": (0x201, 0x202, 1), "right": (0x204, 0x205, 2),
                        "middle": (0x207, 0x208, 0x10)}[button]
        win32gui.PostMessage(target, 0x200, 0, lp)  # WM_MOUSEMOVE
        for i in range(2 if double else 1):
            if i:
                down = {0x201: 0x203, 0x204: 0x206, 0x207: 0x209}[down]  # WM_xBUTTONDBLCLK
            win32gui.PostMessage(target, down, mk, lp)
            time.sleep(0.03)
            win32gui.PostMessage(target, up, 0, lp)
        return f"posted {button} click to {target:#x} at client ({cx},{cy})"

    def post_click(self, window, x, y, button="left", double=False):
        """x,y are pixels inside the window image from window_snapshot."""
        hwnd = self.resolve_window(window)
        l, t, _, _ = win32gui.GetWindowRect(hwnd)
        return self.post_click_screen(hwnd, l + x, t + y, button, double)

    def post_wheel(self, window, x, y, clicks=-3):
        hwnd = self.resolve_window(window)
        l, t, _, _ = win32gui.GetWindowRect(hwnd)
        sx, sy = l + x, t + y
        target = self._deep_child(hwnd, sx, sy)
        win32gui.PostMessage(target, 0x20A, win32api.MAKELONG(0, (clicks * 120) & 0xFFFF),
                             win32api.MAKELONG(sx & 0xFFFF, sy & 0xFFFF))
        return "wheel posted"

    def _focus_child(self, hwnd):
        if self._desk_pool:  # GetGUIThreadInfo only sees threads of its own desktop
            return self._desk_pool.submit(self._focus_child_raw, hwnd).result()
        return self._focus_child_raw(hwnd)

    @staticmethod
    def _focus_child_raw(hwnd):
        tid, _ = win32process.GetWindowThreadProcessId(hwnd)

        class GUITHREADINFO(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", wt.HWND),
                        ("hwndFocus", wt.HWND), ("hwndCapture", wt.HWND), ("hwndMenuOwner", wt.HWND),
                        ("hwndMoveSize", wt.HWND), ("hwndCaret", wt.HWND), ("rcCaret", wt.RECT)]
        gi = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        if user32.GetGUIThreadInfo(tid, ctypes.byref(gi)) and gi.hwndFocus:
            return gi.hwndFocus
        return hwnd

    def post_text(self, window, text):
        top = self.resolve_window(window)
        self._guard_win(top)
        hwnd = self._focus_child(top)
        live = self._live()
        if live:
            self._say(f"Пишу: {text[:80]}")
            if not self.desktop:  # keep the ghost cursor shown on this window while typing
                emit("type", hwnd=int(win32gui.GetAncestor(top, 2) or top), text=text[:80])
        step = min(0.06, 4.0 / max(1, len(text)))
        for ch in text:
            if ch == "\n":
                self._post_vk(hwnd, win32con.VK_RETURN)
            else:
                win32gui.PostMessage(hwnd, win32con.WM_CHAR, ord(ch), 0)
            if live:
                time.sleep(step)
        self._rec().record(top, "typed", None, None, text, delay=0.2)
        return f"posted {len(text)} chars to {hwnd:#x}"

    VK = {"enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08, "delete": 0x2E,
          "space": 0x20, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24,
          "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "ctrl": 0x11, "shift": 0x10, "alt": 0x12,
          **{f"f{i}": 0x6F + i for i in range(1, 13)}}

    def _post_vk(self, hwnd, vk, down=True, up=True):
        sc = user32.MapVirtualKeyW(vk, 0)
        if down:
            win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, vk, 1 | (sc << 16))
        if up:
            win32gui.PostMessage(hwnd, win32con.WM_KEYUP, vk, 1 | (sc << 16) | 0xC0000000)

    def post_keys(self, window, keys):
        """keys like 'ctrl+s', 'enter', 'f5', 'alt+f4' separated by spaces."""
        self._guard_win(self.resolve_window(window))
        hwnd = self._focus_child(self.resolve_window(window))
        if self._live():
            self._say(f"Жму клавиши: {keys}")
            time.sleep(0.4)
        for combo in keys.split():
            parts = combo.lower().split("+")
            vks = [self.VK.get(p, ord(p.upper()) if len(p) == 1 else None) for p in parts]
            if None in vks:
                raise ValueError(f"unknown key in {combo}")
            for vk in vks[:-1]:
                self._post_vk(hwnd, vk, up=False)
            self._post_vk(hwnd, vks[-1])
            for vk in reversed(vks[:-1]):
                self._post_vk(hwnd, vk, down=False)
        self._rec().record(hwnd, "keys", None, None, keys, delay=0.35)
        return f"posted {keys} to {hwnd:#x}"

    # ---------------- pixels ----------------
    def snapshot(self, window, ref=None, max_side=1400):
        hwnd = self.resolve_window(window) if window else None
        if ref:
            el = self.element(ref)
            r = el.CurrentBoundingRectangle
            if not hwnd:
                h = el.CurrentNativeWindowHandle or win32gui.WindowFromPoint(((r.left + r.right) // 2,
                                                                              (r.top + r.bottom) // 2))
                hwnd = win32gui.GetAncestor(h, 2)
        if win32gui.IsIconic(hwnd) or not win32gui.IsWindowVisible(hwnd):
            self.unhide_behind(hwnd)  # opens it under the user's windows, never on top
            time.sleep(0.4)
        l, t, rr, b = win32gui.GetWindowRect(hwnd)
        w, h = rr - l, b - t
        if self._desk_pool:  # painting a hidden window needs a thread that lives on that desktop
            img = self._desk_pool.submit(_grab, hwnd, w, h).result()
        else:
            img = _grab(hwnd, w, h)
        if ref:
            img = img.crop((r.left - l, r.top - t, r.right - l, r.bottom - t))
        scale = 1.0
        if max(img.size) > max_side:
            scale = max_side / max(img.size)
            img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue(), scale, (w, h)

    # ---------------- clipboard ----------------
    @staticmethod
    def clipboard(text=None):
        win32clipboard.OpenClipboard()
        try:
            if text is None:
                try:
                    return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                except TypeError:
                    return ""
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
            return "clipboard set"
        finally:
            win32clipboard.CloseClipboard()

    def wait_for(self, window, name, type="", timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            try:
                r = self.find(window, name=name, type=type, limit=1)
                if r:
                    return r[0]
            except ValueError:
                pass
            time.sleep(0.4)
        raise TimeoutError(f"'{name}' did not appear in {timeout}s")


