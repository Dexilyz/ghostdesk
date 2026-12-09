"""Replay of what Claude last did in a window: recording (winbg side) and playback (ghost side).

Recording: every visible action Claude takes in one of the user's windows (glide, click, typing,
keys) saves a picture of that window plus the action into %LOCALAPPDATA%\\WinBG\\replay. Only the
latest working session is kept (a pause of GAP seconds starts a new one).

Playback: the «Показать, где Claude» button, clicked while Claude is idle, brings that window
forward and plays the session over it: the window as it looked at each step, Claude's orange
cursor gliding and pressing, and a caption with what it did or typed. A click on the replay closes it."""
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor

EV_DIR = os.path.join(os.environ.get("LOCALAPPDATA", "."), "GhostDesk")
REPLAY_DIR = os.path.join(EV_DIR, "replay")
LOG = os.path.join(REPLAY_DIR, "steps.jsonl")
GAP = 90.0          # seconds of silence that start a new recording session
MAX_STEPS = 60      # keep the replay short: the last N steps
_SESSION = {"last": 0.0, "n": 0}   # shared by every recorder (user's windows and hidden ones)
_SESSION_LOCK = threading.Lock()


# ======================================================================= recording (winbg)
class Recorder:
    def __init__(self, grab, hdesk=None, hidden=False):
        self._grab = grab          # winbg._grab(hwnd, w, h) -> PIL image
        self._hidden = hidden      # Claude's own window on the hidden desktop: replay it, never raise it
        # pictures of hidden windows are taken from a thread on the hidden desktop
        self._pool = ThreadPoolExecutor(max_workers=1, initializer=hdesk.SetThreadDesktop if hdesk else None)

    def record(self, hwnd, kind, x=None, y=None, text="", delay=0.0):
        """Queue one step. x, y are screen coordinates (or None). Never raises."""
        try:
            import win32gui
            top = win32gui.GetAncestor(int(hwnd), 2) or int(hwnd)
            now = time.time()
            with _SESSION_LOCK:
                if now - _SESSION["last"] > GAP:
                    shutil.rmtree(REPLAY_DIR, ignore_errors=True)
                    _SESSION["n"] = 0
                os.makedirs(REPLAY_DIR, exist_ok=True)
                _SESSION["last"] = now
                _SESSION["n"] += 1
                n = _SESSION["n"]
            self._pool.submit(self._shot, n, top, kind, x, y, text, now, delay)
        except Exception:
            pass

    def _shot(self, n, top, kind, x, y, text, ts, delay):
        try:
            import win32gui
            if delay:
                time.sleep(delay)
            if not win32gui.IsWindow(top) or win32gui.IsIconic(top):
                return
            l, t, r, b = win32gui.GetWindowRect(top)
            w, h = r - l, b - t
            if w < 50 or h < 50:
                return
            img = self._grab(top, w, h)
            name = f"{n:04d}.jpg"
            img.save(os.path.join(REPLAY_DIR, name), "JPEG", quality=82)
            step = {"ts": ts, "hwnd": int(top), "kind": kind, "text": text or "", "frame": name,
                    "rect": [l, t, w, h], "title": win32gui.GetWindowText(top), "hidden": self._hidden}
            if x is not None:
                step["x"], step["y"] = int(x) - l, int(y) - t
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(step, ensure_ascii=False) + "\n")
        except Exception:
            pass


def load_steps():
    """The last run of steps that happened in one window (the most recent one)."""
    try:
        with open(LOG, encoding="utf-8") as f:
            steps = [json.loads(line) for line in f if line.strip()]
    except (OSError, ValueError):
        return []
    steps.sort(key=lambda s: s["ts"])
    if not steps:
        return []
    last = steps[-1]["hwnd"]
    run = []
    for s in reversed(steps):
        if s["hwnd"] != last:
            break
        run.append(s)
    run.reverse()
    return run[-MAX_STEPS:]


# ======================================================================= playback (ghost)
user32, gdi32, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
# 64-bit handles: every function used here gets its types declared
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.DestroyWindow.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.GetDC.argtypes = [wt.HWND]
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.c_void_p, ctypes.c_void_p, wt.HDC,
                                       ctypes.c_void_p, wt.COLORREF, ctypes.c_void_p, wt.DWORD]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p),
                                   wt.HANDLE, wt.DWORD]
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
WS_POPUP = 0x80000000
WS_EX_OVERLAY = 0x00080000 | 0x00000080 | 0x08000000 | 0x00000008  # LAYERED|TOOLWINDOW|NOACTIVATE|TOPMOST
WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MOUSEACTIVATE, WM_SETCURSOR = 0x201, 0x204, 0x21, 0x20
HWND_TOPMOST = wt.HWND(-1)
FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")


def _font(size, bold=False):
    from PIL import ImageFont
    for name in (("seguisb.ttf", "segoeuib.ttf") if bold else ("segoeui.ttf",)):
        try:
            return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
        except OSError:
            continue
    return ImageFont.load_default()


class Player:
    """Plays load_steps() over the target window. Driven by ghost.step() at 60 fps."""
    GLIDE, HOLD_BEFORE, HOLD_AFTER, INTRO, OUTRO = 0.6, 0.3, 0.8, 0.9, 1.6

    def __init__(self, ghost, steps, rect):
        self.ghost = ghost
        self.steps = steps
        self.rect = rect                      # where to draw: [l, t, w, h] on screen now
        self.cache = {}
        self.timeline = self._build()
        self.t0 = time.time()
        self.done = False
        self._shown_key = None
        self._make_window()

    # ---- schedule: list of (start, kind, step_index, extra) ----
    def _build(self):
        tl, t = [], self.INTRO
        tl.append((0.0, "frame", 0, None))
        tl.append((0.0, "caption", 0, "Повтор: что делал Claude"))
        for i, s in enumerate(self.steps):
            k = s["kind"]
            if k in ("move", "click") and "x" in s:
                tl.append((t, "caption", i, s["text"] or "Веду курсор"))
                if k == "move":
                    tl.append((t, "frame", i, None))
                tl.append((t, "glide", i, None))
                t += self.GLIDE
                if k == "click":
                    tl.append((t, "press", i, None))
                    t += 0.25
                    tl.append((t, "frame", i, None))  # the picture taken just after the click
                    t += self.HOLD_AFTER
                else:
                    t += self.HOLD_BEFORE
            elif k == "typed":
                text = s["text"]
                dur = min(2.0, 0.25 + 0.045 * len(text))
                tl.append((t, "type", i, (text, dur)))
                t += dur
                tl.append((t, "frame", i, None))
                t += self.HOLD_AFTER
            elif k == "note":   # a step with no cursor: a page opened, a script run in Chrome
                tl.append((t, "caption", i, s["text"]))
                t += 0.3
                tl.append((t, "frame", i, None))
                t += 1.4
            elif k == "keys":
                tl.append((t, "caption", i, f"Жму клавиши: {s['text']}"))
                t += 0.4
                tl.append((t, "frame", i, None))
                t += self.HOLD_AFTER
        tl.append((t, "caption", len(self.steps) - 1, "Конец повтора"))
        tl.append((t + self.OUTRO, "end", 0, None))
        return tl

    # ---- window ----
    def _make_window(self):
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

        def proc(h, m, w, l):
            if m == WM_MOUSEACTIVATE:
                return 3  # MA_NOACTIVATE: clicking never steals focus
            if m in (WM_LBUTTONDOWN, WM_RBUTTONDOWN):
                self.done = True
                return 0
            return user32.DefWindowProcW(h, m, w, l)
        self._proc = WNDPROC(proc)

        class WNDCLASS(ctypes.Structure):
            _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                        ("lpszClassName", wt.LPCWSTR)]
        user32.LoadCursorW.restype = wt.HANDLE
        user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
        wc = WNDCLASS(0, self._proc, 0, 0, kernel32.GetModuleHandleW(None), None,
                      user32.LoadCursorW(None, ctypes.c_void_p(32512)), None, None, "ClaudeReplay")
        user32.RegisterClassW(ctypes.byref(wc))  # fails harmlessly when already registered
        l, t, w, h = self.rect
        self.hwnd = user32.CreateWindowExW(WS_EX_OVERLAY, "ClaudeReplay", "Повтор Claude", WS_POPUP,
                                           l, t, w, h, None, None, wc.hInstance, None)
        self.caption = ""
        self.frame_i = 0
        self._render()
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, l, t, w, h, 0x10 | 0x40)  # NOACTIVATE|SHOWWINDOW

    def _frame(self, i):
        from PIL import Image
        name = self.steps[i]["frame"]
        if name not in self.cache:
            try:
                self.cache[name] = Image.open(os.path.join(REPLAY_DIR, name)).convert("RGB")
            except OSError:
                self.cache[name] = None
        return self.cache[name]

    def _render(self):
        key = (self.frame_i, self.caption)
        if key == self._shown_key:
            return
        self._shown_key = key
        self._blit(self.compose())

    def compose(self):
        """The replay picture for the current step: the recorded window, a badge, a caption."""
        from PIL import Image, ImageDraw
        l, t, w, h = self.rect
        src = self._frame(self.frame_i)
        img = Image.new("RGB", (w, h), (24, 24, 28))
        if src is not None:
            img.paste(src.resize((w, h)) if src.size != (w, h) else src, (0, 0))
        d = ImageDraw.Draw(img)
        # badge top-left: this is a recording, click to close
        f_small = _font(15, bold=True)
        badge = "ПОВТОР  ·  нажми, чтобы закрыть"
        bw = int(d.textlength(badge, font=f_small)) + 36
        d.rounded_rectangle((16, 44, 16 + bw, 44 + 34), radius=17, fill=(255, 122, 0))
        d.ellipse((30, 56, 40, 66), fill=(255, 255, 255))
        d.text((48, 50), badge, font=f_small, fill=(255, 255, 255))
        # caption bottom-centre
        if self.caption:
            f = _font(20)
            text = self.caption if len(self.caption) <= 90 else self.caption[:89] + "…"
            tw = int(d.textlength(text, font=f))
            cw, ch = tw + 48, 48
            cx, cy = (w - cw) // 2, h - ch - 36
            d.rounded_rectangle((cx, cy, cx + cw, cy + ch), radius=24, fill=(20, 20, 24),
                                outline=(255, 122, 0), width=2)
            d.text((cx + 24, cy + 10), text, font=f, fill=(255, 255, 255))
        return img

    def _blit(self, img):
        l, t, w, h = self.rect
        data = img.convert("RGBA").tobytes("raw", "BGRA")
        import sys
        gm = sys.modules.get("ghost") or sys.modules["__main__"]  # ghost.py runs as __main__
        BITMAPINFOHEADER, BLENDFUNCTION = gm.BITMAPINFOHEADER, gm.BLENDFUNCTION
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(None, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, data, len(data))
        sdc = user32.GetDC(None)
        mdc = gdi32.CreateCompatibleDC(sdc)
        old = gdi32.SelectObject(mdc, hbmp)
        blend = BLENDFUNCTION(0, 0, 255, 1)
        ptd, sz, pts = wt.POINT(l, t), wt.SIZE(w, h), wt.POINT(0, 0)
        user32.UpdateLayeredWindow(self.hwnd, sdc, ctypes.byref(ptd), ctypes.byref(sz), mdc,
                                   ctypes.byref(pts), 0, ctypes.byref(blend), 2)
        gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(None, sdc)

    def _screen(self, i):
        s = self.steps[i]
        l, t, w, h = self.rect
        sw, sh = s["rect"][2], s["rect"][3]
        return l + s["x"] * w / max(sw, 1), t + s["y"] * h / max(sh, 1)

    # ---- per frame ----
    def tick(self):
        """Advance the replay; returns False once it has finished."""
        if self.done:
            return False
        g = self.ghost
        now = time.time() - self.t0
        while self.timeline and self.timeline[0][0] <= now:
            start, kind, i, extra = self.timeline.pop(0)
            if kind == "frame":
                self.frame_i = i
            elif kind == "caption":
                self.caption = extra
            elif kind == "glide":
                tgt = self._screen(i)
                src = g.pos or (tgt[0] + 80, tgt[1] + 60)
                g.anim = (src, tgt, time.time(), self.GLIDE * 0.9)
            elif kind == "press":
                g.press_t = time.time()
            elif kind == "type":
                self._typing = (time.time(), extra[0], extra[1])
            elif kind == "end":
                self.done = True
                return False
        typing = getattr(self, "_typing", None)
        if typing:
            t0, text, dur = typing
            p = min(1.0, (time.time() - t0) / dur)
            self.caption = "Пишу: " + text[:max(1, int(len(text) * p))]
            if p >= 1:
                self._typing = None
        g.target = self.hwnd
        g.last_event = time.time()
        self._render()
        return True

    def close(self):
        user32.DestroyWindow(self.hwnd)
        self.cache.clear()
