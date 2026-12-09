"""The "Показать, где Claude" button on the taskbar, between the tray arrow and the system icons.

It is a notification-area icon that is pinned (promoted) so it always stays visible next to the
arrow: one click, no menus. Grey cursor = Claude is not working in any window; orange cursor
with a green dot = Claude is working right now. Clicking brings Claude's window to the front, where
the user sees the orange cursor at work. Lives inside the ghost-cursor process."""
import ctypes
import ctypes.wintypes as wt
import os
import sys
import time
import winreg

user32, shell32, kernel32 = ctypes.windll.user32, ctypes.windll.shell32, ctypes.windll.kernel32
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.LoadImageW.restype = wt.HANDLE
user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.IsIconic.argtypes = [wt.HWND]
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, ctypes.c_void_p]
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", wt.HICON)]


shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]

NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = 0, 1, 2, 4
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO, NIF_GUID, NIF_SHOWTIP = 1, 2, 4, 0x10, 0x20, 0x80
WM_TRAY = 0x8000 + 77
NIN_SELECT, NIN_KEYSELECT, WM_CONTEXTMENU = 0x400, 0x401, 0x7B
MENU_SHOW, MENU_QUIT, MENU_CLAUDE_APP = 1, 2, 3
# Fixed identity, so Windows remembers that the button is pinned next to the arrow. Windows ties a
# GUID to one program path: ...4212 belongs to ClaudeWhere.exe (named «Показать, где Claude» in
# Settings), ...4211 to plain pythonw.exe. Never reuse a GUID under another exe.
import sys as _sys
import hashlib as _hl
# one GUID per exe path (Windows refuses a GUID under a second path)
_TAIL = _hl.sha1(os.path.abspath(_sys.executable).lower().encode()).digest()[:8]
BUTTON_GUID = GUID(0x6A1C5E2B, 0x9D3F, 0x4C7B, (ctypes.c_ubyte * 8)(*_TAIL))

HERE = os.path.dirname(os.path.abspath(__file__))


def log(text):
    try:
        with open(os.path.join(os.environ.get("LOCALAPPDATA", "."), "GhostDesk", "button.log"), "a",
                  encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + text + "\n")
    except OSError:
        pass


def _title(hwnd):
    buf = ctypes.create_unicode_buffer(200)
    user32.GetWindowTextW(hwnd, buf, 200)
    return buf.value.strip()


class WhereButton:
    def __init__(self, ghost):
        self.ghost = ghost
        from cursor_art import save_icons
        icons = save_icons(os.path.join(HERE, "icons"))
        size = user32.GetSystemMetrics(49)  # SM_CXSMICON, the taskbar icon size at this DPI
        self.icons = {k: user32.LoadImageW(None, p, 1, size, size, 0x10) for k, p in icons.items()}
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        self._proc = WNDPROC(self.wndproc)

        class WNDCLASS(ctypes.Structure):
            _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                        ("lpszClassName", wt.LPCWSTR)]
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASS(0, self._proc, 0, 0, hinst, None, None, None, None, "ClaudeWhereButton")
        user32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(0, "ClaudeWhereButton", "Claude where", 0, 0, 0, 0, 0,
                                           None, None, hinst, None)
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.state = None
        self.tip = ""
        self.use_guid = True
        self.add()

    # ---- the icon ----
    def _nid(self, flags):
        n = NOTIFYICONDATAW()
        n.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        n.hWnd = self.hwnd
        n.uID = 1
        n.uFlags = flags | (NIF_GUID if self.use_guid else 0)
        n.guidItem = BUTTON_GUID
        return n

    def add(self):
        n = self._nid(NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP)
        n.uCallbackMessage = WM_TRAY
        n.hIcon = self.icons["idle"]
        n.szTip = "Показать, где Claude"
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
        watch = PinWatch()  # must be listening BEFORE the icon appears
        ok = shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(n))
        log(f"pinned the moment Windows registered it: {watch.finish()}")
        log(f"add with guid: {ok}, icon handle {self.icons['idle']}")
        if not ok:
            self.use_guid = False  # a GUID is tied to one exe path; fall back to a plain id
            n = self._nid(NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP)
            n.uCallbackMessage, n.hIcon, n.szTip = WM_TRAY, self.icons["idle"], "Показать, где Claude"
            log(f"add without guid: {shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(n))}")
        v = self._nid(0)
        v.uVersion = 4
        shell32.Shell_NotifyIconW(NIM_SETVERSION, ctypes.byref(v))
        self.state = "idle"
        log(f"pinned keys: {pin_next_to_arrow()}")

    def update(self, working, title):
        state = "working" if working else "idle"
        g = self.ghost
        hidden_now = g.hidden_working() and (g.hidden_since() >= g.last_event or not title)
        tip = ("Claude работает в своих скрытых программах. Нажми, чтобы смотреть" if hidden_now else
               f"Claude работает в окне «{title[:60]}». Нажми, чтобы показать" if working and title else
               "Claude сейчас не работает в окнах. Нажми, чтобы открыть последнее" if self.ghost.target else
               "Claude сейчас не работает в окнах")
        if state == self.state and tip == self.tip:
            return
        n = self._nid(NIF_ICON | NIF_TIP | NIF_SHOWTIP)
        n.hIcon = self.icons[state]
        n.szTip = tip[:127]
        ok = shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(n))
        if state != self.state:
            log(f"state {self.state} -> {state} ({'ok' if ok else 'failed'}): {tip}")
        self.state, self.tip = state, tip

    def remove(self):
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))

    def balloon(self, title, text):
        if time.time() - getattr(self, "_balloon_t", 0) < 12:
            return   # one message at a time: repeated clicks must not queue a stream of them
        self._balloon_t = time.time()
        n = self._nid(NIF_INFO)
        n.szInfoTitle = title[:63]
        n.szInfo = text[:255]
        n.dwInfoFlags = 0x10 | 0x20  # NIIF_NOSOUND | NIIF_RESPECT_QUIET_TIME
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(n))

    # ---- clicks ----
    def show_claude(self):
        g = self.ghost
        if g.hidden_working() and (g.hidden_since() >= g.last_event or not g.target
                                   or not user32.IsWindow(g.target)):
            # Claude works where nobody sees: open the live view of its hidden desktop
            self.open_viewer()
            return
        if self.ghost.replay or not self.ghost.working():
            # idle: open the last window and replay what Claude did there
            try:
                if self.ghost.start_replay():
                    return
            except Exception as e:
                log(f"replay failed: {e!r}")
        t = self.ghost.target
        if not t or not user32.IsWindow(t):
            self.balloon("Claude сейчас ничего не делает", "Когда Claude начнёт работать в каком-то окне, "
                         "значок станет оранжевым, и по нажатию откроется это окно.")
            return
        if user32.IsIconic(t) or not user32.IsWindowVisible(t):
            user32.ShowWindow(t, 9)  # SW_RESTORE
        user32.SetForegroundWindow(t)  # allowed: the user just clicked our button
        self.ghost.last_event = time.time()  # keep the orange cursor visible while they look

    def open_viewer(self):
        h = user32.FindWindowW(None, "Claude за работой")
        if h:
            if user32.IsIconic(h):
                user32.ShowWindow(h, 9)
            user32.SetForegroundWindow(h)  # allowed: the user just clicked our button
            return
        import subprocess
        here = os.path.dirname(os.path.abspath(__file__))
        exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        subprocess.Popen([exe if os.path.exists(exe) else sys.executable, os.path.join(here, "viewer.py")],
                         cwd=here)
        log("viewer opened for hidden work")

    def menu(self):
        m = user32.CreatePopupMenu()
        user32.AppendMenuW(m, 0, MENU_SHOW, "Показать, где Claude")
        user32.AppendMenuW(m, 0x800, 0, None)  # separator
        import settings
        on = bool(settings.get("claude_app", False))
        user32.AppendMenuW(m, 0x8 if on else 0, MENU_CLAUDE_APP, "Работать в приложении Claude")  # MF_CHECKED
        user32.AppendMenuW(m, 0x800, 0, None)
        user32.AppendMenuW(m, 0, MENU_QUIT, "Закрыть кнопку и курсор Claude")
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(m, 0x100 | 0x20, pt.x, pt.y, 0, self.hwnd, None)  # RETURNCMD|BOTTOMALIGN
        user32.DestroyMenu(m)
        user32.PostMessageW(self.hwnd, 0, 0, 0)
        if cmd == MENU_SHOW:
            self.show_claude()
        elif cmd == MENU_CLAUDE_APP:
            settings.put("claude_app", not on)
            log(f"claude app work: {not on}")
        elif cmd == MENU_QUIT:
            log("closed from the right-click menu")
            self.remove()
            user32.PostQuitMessage(0)

    def wndproc(self, h, msg, wp, lp):
        if msg == WM_TRAY:
            ev = lp & 0xFFFF
            if ev in (NIN_SELECT, NIN_KEYSELECT):
                self.show_claude()
            elif ev == WM_CONTEXTMENU:
                self.menu()
            return 0
        if msg == self.taskbar_created:  # Explorer restarted: put the button back
            self.add()
            return 0
        return user32.DefWindowProcW(h, msg, wp, lp)


def _promote_real(sub):
    """Writes IsPromoted=1 through WMI as well. A program started by an app in a package
    container (the Claude app) writes HKCU into the container's own copy, which Explorer
    never reads; the WMI registry provider writes the user's real hive."""
    try:
        import win32api
        import win32com.client
        import win32security
        tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 0x8)
        sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(tok, 1)[0])
        reg = win32com.client.GetObject(r"winmgmts:\\.\root\default:StdRegProv")
        p = reg.Methods_("SetDWORDValue").InParameters.SpawnInstance_()
        p.Properties_.Item("hDefKey").Value = 0x80000003          # HKEY_USERS
        p.Properties_.Item("sSubKeyName").Value = sid + r"\Control Panel\NotifyIconSettings" + "\\" + sub
        p.Properties_.Item("sValueName").Value = "IsPromoted"
        p.Properties_.Item("uValue").Value = 1
        out = reg.ExecMethod_("SetDWORDValue", p)
        if out.Properties_.Item("ReturnValue").Value != 0:
            raise OSError(f"StdRegProv returned {out.Properties_.Item('ReturnValue').Value}")
        return True
    except Exception as e:  # noqa: BLE001
        log(f"WMI pin failed: {e!r}")
        return False


class PinWatch:
    """Windows shows a new tray icon on the taskbar itself only if IsPromoted=1 is written the
    moment Explorer creates the icon's settings key (later writes wait for an Explorer restart).
    So: listen for the key before adding the icon, and write the value as soon as it appears."""
    ROOT = r"Control Panel\NotifyIconSettings"

    def __init__(self):
        import win32api
        import win32event
        self.exe = win32api.GetModuleFileName(None).lower()
        self.event = win32event.CreateEvent(None, False, False, None)
        self.key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.ROOT, 0, winreg.KEY_READ | winreg.KEY_NOTIFY)
        self.before = set(self._subkeys())
        self._arm()

    def _arm(self):
        import win32api
        win32api.RegNotifyChangeKeyValue(self.key.handle, True, 0x1 | 0x4, self.event, True)

    def _subkeys(self):
        out, i = [], 0
        while True:
            try:
                out.append(winreg.EnumKey(self.key, i))
            except OSError:
                return out
            i += 1

    def _try_pin(self):
        done = 0
        for sub in self._subkeys():
            try:
                with winreg.OpenKey(self.key, sub, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as s:
                    path = winreg.QueryValueEx(s, "ExecutablePath")[0].lower()
                    if path.startswith("{"):
                        path = path.split("}", 1)[1]
                    if not self.exe.endswith(path):
                        continue
                    try:
                        promoted = winreg.QueryValueEx(s, "IsPromoted")[0]
                    except OSError:
                        promoted = None
                    if promoted is None or (sub not in self.before and promoted != 1):
                        winreg.SetValueEx(s, "IsPromoted", 0, winreg.REG_DWORD, 1)
                        done += 1
                    elif promoted == 1 and sub not in self.before:
                        done += 1
                    _promote_real(sub)
            except OSError:
                continue
        return done

    def finish(self, timeout=4.0):
        import win32event
        end = time.time() + timeout
        pinned = self._try_pin()
        while not pinned and time.time() < end:
            if win32event.WaitForSingleObject(self.event, 100) == 0:
                pinned = self._try_pin()
                self._arm()
        self.key.Close()
        return pinned


def pin_next_to_arrow():
    """Windows 11 keeps every tray icon's settings under NotifyIconSettings. IsPromoted=1 puts
    ours on the taskbar itself (next to the arrow) instead of inside the arrow's menu."""
    import win32api
    exe = win32api.GetModuleFileName(None).lower()
    root = r"Control Panel\NotifyIconSettings"
    pinned = 0
    for _ in range(20):  # Explorer writes the key a moment after the icon is added
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root) as k:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(k, i)
                    except OSError:
                        break
                    i += 1
                    with winreg.OpenKey(k, sub, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as s:
                        try:
                            path = winreg.QueryValueEx(s, "ExecutablePath")[0].lower()
                        except OSError:
                            continue
                        if path.startswith("{"):  # "{known-folder-guid}\rest\of\path"
                            path = path.split("}", 1)[1]
                        if exe.endswith(path):
                            winreg.SetValueEx(s, "IsPromoted", 0, winreg.REG_DWORD, 1)
                            _promote_real(sub)
                            pinned += 1
        except OSError:
            return 0
        if pinned:
            return pinned
        time.sleep(0.25)
    return 0
