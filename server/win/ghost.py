"""Claude's ghost cursor on the user's own screen.

A tiny transparent, click-through window with the orange cursor. Every frame it is re-stacked
directly above the window Claude is working in, so it is covered by whatever covers that window:
the user only sees it after switching to that window. It never takes focus and never touches the
real mouse. Reads events.jsonl written by winbg.py: move / click / type / hide, each with the
target top-level hwnd and screen coordinates."""
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cursor_art import render  # noqa: E402

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

user32, gdi32, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.GetWindow.restype = wt.HWND
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsIconic.argtypes = [wt.HWND]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.SetWindowRgn.argtypes = [wt.HWND, wt.HRGN, wt.BOOL]
user32.GetDC.restype = wt.HDC
user32.GetDC.argtypes = [wt.HWND]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.CreateRectRgn.restype = wt.HRGN
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p),
                                   wt.HANDLE, wt.DWORD]
user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.c_void_p, ctypes.c_void_p, wt.HDC,
                                       ctypes.c_void_p, wt.COLORREF, ctypes.c_void_p, wt.DWORD]
user32.PeekMessageW.argtypes = [ctypes.c_void_p, wt.HWND, wt.UINT, wt.UINT, wt.UINT]

EV_DIR = os.path.join(os.environ.get("LOCALAPPDATA", "."), "GhostDesk")
EV_FILE = os.path.join(EV_DIR, "events.jsonl")
ALIVE = os.path.join(EV_DIR, "ghost.alive")
WORK_IDLE = 25.0  # seconds without events before the tray says Claude is idle
HIDDEN_ACTIVE = os.path.join(EV_DIR, "hidden.active")  # touched by every hidden action
IDLE_HIDE = float("inf")  # the cursor never fades: it stays where Claude left it, like a mouse

WS_POPUP = 0x80000000
WS_EX = 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000  # LAYERED|TRANSPARENT|TOOLWINDOW|NOACTIVATE
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW, SWP_HIDEWINDOW = 1, 2, 4, 0x10, 0x40, 0x80
GW_HWNDNEXT, GW_HWNDPREV = 2, 3
WS_EX_TOPMOST = 0x8


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte),
                ("fmt", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


def to_bitmap(img):
    """PIL RGBA -> (hbitmap, w, h) premultiplied BGRA top-down DIB."""
    w, h = img.size
    r, g, b, a = img.split()
    from PIL import ImageChops
    r, g, b = (ImageChops.multiply(c, a) for c in (r, g, b))
    from PIL import Image
    data = Image.merge("RGBA", (b, g, r, a)).tobytes()
    bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    gdi32.CreateDIBSection.restype = wt.HBITMAP
    hbmp = gdi32.CreateDIBSection(None, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    ctypes.memmove(bits, data, len(data))
    return hbmp, w, h


def _arrow_px():
    """As tall as the system arrow (about 20 px at 100 %), scaled with the screen's DPI."""
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
    except Exception:
        dpi = 96
    return round(21 * dpi / 96)


ARROW_PX = _arrow_px()


class Ghost:
    def __init__(self):
        self.frames = []  # press amount 0..1 -> bitmap
        for i in range(6):
            img, hot = render(ARROW_PX, press=i / 5)
            self.frames.append(to_bitmap(img) + (hot,))
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        self._proc = WNDPROC(lambda h, m, w, l: user32.DefWindowProcW(h, m, w, l))

        class WNDCLASS(ctypes.Structure):
            _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                        ("lpszClassName", wt.LPCWSTR)]
        wc = WNDCLASS(0, self._proc, 0, 0, kernel32.GetModuleHandleW(None), None, None, None, None,
                      "ClaudeGhostCursor")
        user32.RegisterClassW(ctypes.byref(wc))
        user32.CreateWindowExW.restype = wt.HWND
        self.hwnd = user32.CreateWindowExW(WS_EX, "ClaudeGhostCursor", "Claude cursor", WS_POPUP,
                                           0, 0, 1, 1, None, None, wc.hInstance, None)
        # Claude's own text caret: an orange bar where Claude is typing (the arrow stays put)
        self.caret_hwnd = user32.CreateWindowExW(WS_EX, "ClaudeGhostCursor", "Claude caret", WS_POPUP,
                                                 0, 0, 1, 1, None, None, wc.hInstance, None)
        # the orange frame + «Claude · what it does» card around the window Claude works in
        from frame import Frame

        def make(title):
            return user32.CreateWindowExW(WS_EX, "ClaudeGhostCursor", title, WS_POPUP,
                                          0, 0, 1, 1, None, None, wc.hInstance, None)
        self.frame = Frame(self, make, to_bitmap, ARROW_PX / 21)
        self.caret = None          # (x, top, h, time, hwnd)
        self.caret_bmp = None      # (h, hbitmap, w)
        self.caret_shown = False
        self.screen_dc = user32.GetDC(None)
        self.mem_dc = gdi32.CreateCompatibleDC(self.screen_dc)
        self.target = None
        self.pos = None
        self.anim = None  # (from, to, t0, dur)
        self.press_t = 0.0
        self.last_event = 0.0
        self.shown = False
        self.cur_frame = -1
        self.ev_pos = os.path.getsize(EV_FILE) if os.path.exists(EV_FILE) else 0
        self.tray = None
        self._tray_t = 0.0
        self.replay = None  # replay.Player while a replay is playing
        gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
        gdi32.DeleteDC.argtypes = [wt.HDC]
        user32.DestroyWindow.argtypes = [wt.HWND]
        user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        if os.environ.get("GHOSTDESK_BUTTON", "1") != "0":
            from tray import WhereButton
            self.tray = WhereButton(self)

    def working(self):
        if self.replay:
            return False
        t = self.target
        return bool(t and user32.IsWindow(t) and time.time() - self.last_event < WORK_IDLE)             or self.hidden_working()

    @staticmethod
    def hidden_since():
        try:
            return os.path.getmtime(HIDDEN_ACTIVE)
        except OSError:
            return 0.0

    def hidden_working(self):
        """Claude is busy in its own invisible programs (hidden desktop, its Chrome)."""
        return time.time() - self.hidden_since() < WORK_IDLE

    # ---- replay of the last session ----
    def start_replay(self):
        """Bring Claude's last window forward and play what Claude did there. False if nothing recorded."""
        import replay
        if self.replay:
            self.stop_replay()
            return True
        steps = replay.load_steps()
        if not steps:
            return False
        hwnd = steps[-1]["hwnd"]
        rect = list(steps[-1]["rect"])
        if steps[-1].get("hidden"):
            # Claude's own hidden window: it stays hidden, the replay plays in the middle of the screen
            sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            k = min(1.0, (sw * 0.8) / max(rect[2], 1), (sh * 0.8) / max(rect[3], 1))
            w, h = int(rect[2] * k), int(rect[3] * k)
            rect = [(sw - w) // 2, (sh - h) // 2, w, h]
            hwnd = 0
        elif user32.IsWindow(hwnd):
            if user32.IsIconic(hwnd) or not user32.IsWindowVisible(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)  # allowed: the user just clicked our button
            time.sleep(0.25)
            r = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            rect = [r.left, r.top, r.right - r.left, r.bottom - r.top]
        self._after_replay = hwnd if hwnd and user32.IsWindow(hwnd) else None
        self.pos = None
        self.replay = replay.Player(self, steps, rect)
        return True

    def stop_replay(self):
        if not self.replay:
            return
        self.replay.close()
        self.replay = None
        self.anim = None
        user32.SetWindowPos(self.hwnd, wt.HWND(-2), 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        self.target = getattr(self, "_after_replay", None)
        self.last_event = 0.0  # idle again: the cursor hides

    # ---- events ----
    def read_events(self):
        try:
            if os.path.getsize(EV_FILE) < self.ev_pos:
                self.ev_pos = 0
            with open(EV_FILE, "r", encoding="utf-8") as f:
                f.seek(self.ev_pos)
                data = f.read()
                self.ev_pos = f.tell()
        except FileNotFoundError:
            return
        for line in data.splitlines():
            try:
                e = json.loads(line)
            except Exception:
                continue
            if not e.get("hwnd"):
                continue  # hidden-desktop events belong to the viewer
            if self.replay:  # Claude is working again: live beats the replay
                self.stop_replay()
            k = e.get("kind")
            self.last_event = time.time()
            if k == "hide":
                self.target = None
                continue
            self.target = int(e["hwnd"])
            if e.get("text"):
                self.frame.status(e["text"])
            if k == "caret":
                self.caret = (float(e["x"]), float(e["y"]), float(e.get("h", 18)), time.time(), self.target)
                continue
            if "x" in e:
                tgt = (float(e["x"]), float(e["y"]))
                start = self.pos or (tgt[0] + 60, tgt[1] + 50)
                self.anim = (start, tgt, time.time(), float(e.get("dur", 0.4)))
            if k == "click":
                self.press_t = time.time() + float(e.get("dur", 0.0))

    # ---- drawing ----
    def frame_index(self):
        age = time.time() - self.press_t
        if age < 0 or age > 0.28:
            return 0
        p = math.sin(math.pi * age / 0.28)  # squeeze in and out
        return int(round(p * 5))

    CARET_RGB = (216, 90, 48)
    CARET_LINGER = 3.0

    def _caret_bitmap(self, h):
        if self.caret_bmp and self.caret_bmp[0] == h:
            return self.caret_bmp
        from PIL import Image, ImageDraw
        w = max(3, round(h / 9))
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(img).rounded_rectangle((0, 0, w - 1, h - 1), w / 2, fill=self.CARET_RGB + (255,))
        if self.caret_bmp:
            gdi32.DeleteObject(self.caret_bmp[1])
        hbmp, _, _ = to_bitmap(img)
        self.caret_bmp = (h, hbmp, w)
        return self.caret_bmp

    def place_caret(self):
        """Solid while Claude types, blinks for a moment after, then gone. Stacked like the arrow:
        right above the target window, so it is covered by whatever covers that window."""
        c = self.caret
        show = False
        if c and not self.replay:
            x, top, h, t0, hwnd = c
            idle = time.time() - t0
            show = (idle < self.CARET_LINGER and user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd)
                    and not user32.IsIconic(hwnd) and (idle < 0.5 or (idle - 0.5) % 1.06 < 0.53))
        if not show:
            if self.caret_shown:
                user32.ShowWindow(self.caret_hwnd, 0)
                self.caret_shown = False
            return
        hh, hbmp, w = self._caret_bitmap(max(8, int(round(h))))
        px, py = int(round(x - w / 2)), int(round(top))
        if getattr(self, "_caret_drawn", None) != (px, py, hh):
            old = gdi32.SelectObject(self.mem_dc, hbmp)
            blend = BLENDFUNCTION(0, 0, 255, 1)
            ptd, sz, pts = wt.POINT(px, py), wt.SIZE(w, hh), wt.POINT(0, 0)
            user32.UpdateLayeredWindow(self.caret_hwnd, self.screen_dc, ctypes.byref(ptd), ctypes.byref(sz),
                                       self.mem_dc, ctypes.byref(pts), 0, ctypes.byref(blend), 2)
            gdi32.SelectObject(self.mem_dc, old)
            self._caret_drawn = (px, py, hh)
        flags = SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_SHOWWINDOW
        above = user32.GetWindow(hwnd, GW_HWNDPREV)
        if above in (self.caret_hwnd, self.hwnd):
            insert = self.hwnd if above == self.hwnd else None    # already right above the target
            if insert is None:
                flags |= SWP_NOZORDER
        elif above and not (user32.GetWindowLongW(above, -20) & WS_EX_TOPMOST
                            and not user32.GetWindowLongW(hwnd, -20) & WS_EX_TOPMOST):
            insert = above
        else:
            insert = wt.HWND(0)
        user32.SetWindowPos(self.caret_hwnd, insert, 0, 0, 0, 0, flags)
        self.caret_shown = True

    def place(self):
        t = self.target
        idle = time.time() - self.last_event > IDLE_HIDE
        if (not t or idle or not user32.IsWindow(t) or not user32.IsWindowVisible(t)
                or user32.IsIconic(t) or self.pos is None):
            if self.shown:
                user32.ShowWindow(self.hwnd, 0)
                self.shown = False
            return
        fi = self.frame_index()
        hbmp, w, h, hot = self.frames[fi]
        x, y = int(self.pos[0] - hot[0]), int(self.pos[1] - hot[1])
        if fi != self.cur_frame or not self.shown:
            old = gdi32.SelectObject(self.mem_dc, hbmp)
            blend = BLENDFUNCTION(0, 0, 255, 1)
            ptd, sz, pts = wt.POINT(x, y), wt.SIZE(w, h), wt.POINT(0, 0)
            user32.UpdateLayeredWindow(self.hwnd, self.screen_dc, ctypes.byref(ptd), ctypes.byref(sz),
                                       self.mem_dc, ctypes.byref(pts), 0, ctypes.byref(blend), 2)
            gdi32.SelectObject(self.mem_dc, old)
            self.cur_frame = fi
        # clip to the target window so the cursor never hangs outside it
        r = wt.RECT()
        user32.GetWindowRect(t, ctypes.byref(r))
        clip = (r.left - x, r.top - y, r.right - x, r.bottom - y)
        if clip != getattr(self, "_clip", None):
            user32.SetWindowRgn(self.hwnd, gdi32.CreateRectRgn(*clip), False)
            self._clip = clip
        # stack directly above the target window, i.e. just under whatever window is above it
        flags = SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW
        above = user32.GetWindow(t, GW_HWNDPREV)
        if self.replay:
            insert = wt.HWND(-1)  # HWND_TOPMOST: above the (topmost) replay picture
        elif above == self.hwnd:
            flags |= SWP_NOZORDER
            insert = None
        elif above and not (user32.GetWindowLongW(above, -20) & WS_EX_TOPMOST
                            and not user32.GetWindowLongW(t, -20) & WS_EX_TOPMOST):
            insert = above        # goes right below `above` = right above the target
        else:
            insert = wt.HWND(0)   # target is the top normal window: HWND_TOP
        user32.SetWindowPos(self.hwnd, insert, x, y, 0, 0, flags)
        self.shown = True

    def step(self):
        self.read_events()
        if self.replay:
            try:
                alive = self.replay.tick()
            except Exception:
                import traceback
                with open(os.path.join(EV_DIR, "ghost.log"), "a", encoding="utf-8") as f:
                    f.write(time.ctime() + " replay\n" + traceback.format_exc() + "\n")
                alive = False
            if not alive:
                self.stop_replay()
        if self.anim:
            (x0, y0), (x1, y1), t0, dur = self.anim
            p = min(1.0, (time.time() - t0) / max(dur, 0.01))
            p = p * p * (3 - 2 * p)  # smoothstep
            self.pos = (x0 + (x1 - x0) * p, y0 + (y1 - y0) * p)
            if p >= 1:
                self.anim = None
        self.place()
        self.place_caret()
        try:
            self.frame.place(self.target, {self.hwnd, self.caret_hwnd, self.frame.border, self.frame.card})
        except Exception:
            import traceback
            with open(os.path.join(EV_DIR, "ghost.log"), "a", encoding="utf-8") as f:
                f.write(time.ctime() + " frame\n" + traceback.format_exc() + "\n")
            self.frame.hide()
        if self.tray and time.time() - self._tray_t > 0.4:
            self._tray_t = time.time()
            title = ""
            if self.target and user32.IsWindow(self.target):
                buf = ctypes.create_unicode_buffer(200)
                user32.GetWindowTextW(self.target, buf, 200)
                title = buf.value.strip()
            self.tray.update(self.working(), title)

    def run(self):
        msg = wt.MSG()
        last_alive = 0
        while True:
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x12:  # WM_QUIT
                    return
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            self.step()
            if time.time() - last_alive > 1:
                with open(ALIVE, "w") as f:
                    f.write(str(os.getpid()))
                last_alive = time.time()
            time.sleep(1 / 60)


if __name__ == "__main__":
    os.makedirs(EV_DIR, exist_ok=True)
    kernel32.CreateMutexW.restype = wt.HANDLE
    kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
    _mutex = kernel32.CreateMutexW(None, False, "Local\\ClaudeGhostCursor")
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS: one cursor + button is enough
        sys.exit(0)
    g = None
    try:
        g = Ghost()
        g.run()
    except Exception:
        import traceback
        with open(os.path.join(EV_DIR, "ghost.log"), "a", encoding="utf-8") as f:
            f.write(time.ctime() + "\n" + traceback.format_exc() + "\n")
        raise
    finally:
        if g and g.tray:
            g.tray.remove()
        try:
            os.remove(ALIVE)
        except OSError:
            pass
