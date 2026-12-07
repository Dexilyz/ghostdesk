"""WinBG viewer: a live window on the user's screen that shows what Claude does on the
invisible desktop - the programs, a cursor that moves to each target, click ripples and a
status line ("Нажимаю «OK»", "Пишу: ..."). View only: it never sends input anywhere."""
import ctypes
import json
import math
import os
import threading
import time
import tkinter as tk

import win32con
import win32gui
import win32service
import win32ui
from PIL import Image, ImageTk

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

user32 = ctypes.windll.user32
EV_DIR = os.path.join(os.environ.get("LOCALAPPDATA", "."), "GhostDesk")
EV_FILE = os.path.join(EV_DIR, "events.jsonl")
ALIVE = os.path.join(EV_DIR, "viewer.alive")
DESKTOP = "GhostDesk"
FPS = 15
BG = "#15171c"
ACCENT = "#ff8a3d"

os.makedirs(EV_DIR, exist_ok=True)

frame = {"img": None, "box": None}  # latest composite and its screen-space box (l, t, r, b)


def grab(hwnd):
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    if w < 2 or h < 2:
        return None, None
    hdc = win32gui.GetWindowDC(hwnd)
    mdc = win32ui.CreateDCFromHandle(hdc)
    sdc = mdc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mdc, w, h)
    sdc.SelectObject(bmp)
    user32.PrintWindow(hwnd, sdc.GetSafeHdc(), 2)
    img = Image.frombuffer("RGB", (w, h), bmp.GetBitmapBits(True), "raw", "BGRX", 0, 1)
    win32gui.DeleteObject(bmp.GetHandle())
    sdc.DeleteDC()
    mdc.DeleteDC()
    win32gui.ReleaseDC(hwnd, hdc)
    return img, (l, t)


def capture_loop():
    # this thread lives on the invisible desktop, so it can see and paint its windows
    try:
        d = win32service.OpenDesktop(DESKTOP, 0, False, win32con.GENERIC_ALL)
    except Exception:
        d = win32service.CreateDesktop(DESKTOP, 0, win32con.GENERIC_ALL, None)
    d.SetThreadDesktop()
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    box = None
    while True:
        t0 = time.time()
        try:
            hs = [int(h) for h in d.EnumDesktopWindows()]
        except Exception:
            hs = []
        wins = []
        for h in hs:  # top of z-order first
            if (win32gui.GetParent(h) == 0 and win32gui.IsWindowVisible(h)
                    and not win32gui.IsIconic(h) and win32gui.GetWindowText(h)):
                r = win32gui.GetWindowRect(h)
                if r[2] - r[0] > 40 and r[3] - r[1] > 30:
                    wins.append((h, r))
        if wins:
            l = max(0, min(r[0] for _, r in wins) - 30)
            t = max(0, min(r[1] for _, r in wins) - 30)
            rr = min(sw, max(r[2] for _, r in wins) + 30)
            bb = min(sh, max(r[3] for _, r in wins) + 30)
            nb = [l, t, rr, bb]
            # keep the view steady: only grow, or reset when windows change a lot
            if box is None or nb[0] < box[0] or nb[1] < box[1] or nb[2] > box[2] or nb[3] > box[3] \
                    or (rr - l) * (bb - t) < 0.5 * (box[2] - box[0]) * (box[3] - box[1]):
                box = nb
            canvas = Image.new("RGB", (box[2] - box[0], box[3] - box[1]), (28, 31, 38))
            for h, _ in reversed(wins):
                try:
                    img, (x, y) = grab(h)
                    if img:
                        canvas.paste(img, (x - box[0], y - box[1]))
                except Exception:
                    pass
            frame["img"], frame["box"] = canvas, tuple(box)
        else:
            frame["img"], frame["box"], box = None, None, None
        time.sleep(max(0.0, 1.0 / FPS - (time.time() - t0)))


class Viewer:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Claude за работой — WinBG")
        self.root.configure(bg=BG)
        self.root.geometry("900x620+60+60")
        self.cv = tk.Canvas(self.root, bg=BG, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        self.status = tk.Label(self.root, text="Жду, что Claude начнёт делать", bg="#0e0f13", fg="#d7dae0",
                               font=("Segoe UI", 12), anchor="w", padx=14, pady=8)
        self.status.pack(fill="x")
        self.top = tk.BooleanVar(value=False)
        tk.Checkbutton(self.status, text="Поверх окон", variable=self.top, command=self.toggle_top,
                       bg="#0e0f13", fg="#9aa0aa", selectcolor="#0e0f13", activebackground="#0e0f13",
                       font=("Segoe UI", 10)).pack(side="right")
        self.tkimg = None
        self.map = None  # (scale, ox, oy, box)
        self.cur = None  # current cursor position in screen space
        self.anim = None  # (from, to, t0, dur)
        self.ripples = []  # (x, y, t0)
        self.ev_pos = 0
        if os.path.exists(EV_FILE):
            self.ev_pos = os.path.getsize(EV_FILE)
        self.tick()

    def toggle_top(self):
        self.root.attributes("-topmost", self.top.get())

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
            k = e.get("kind")
            if e.get("text"):
                self.status.config(text=e["text"])
            if k in ("move", "click") and "x" in e:
                tgt = (e["x"], e["y"])
                start = self.cur or (tgt[0] - 120, tgt[1] + 90)
                self.anim = (start, tgt, time.time(), float(e.get("dur", 0.45)))
            if k == "click":
                self.ripples.append((e["x"], e["y"], time.time() + float(e.get("dur", 0.45)) * 0.9))

    def to_canvas(self, x, y):
        s, ox, oy, box = self.map
        return ox + (x - box[0]) * s, oy + (y - box[1]) * s

    def tick(self):
        try:
            with open(ALIVE, "w") as f:
                f.write(str(os.getpid()))
        except Exception:
            pass
        self.read_events()
        cw, ch = max(1, self.cv.winfo_width()), max(1, self.cv.winfo_height())
        self.cv.delete("all")
        img, box = frame["img"], frame["box"]
        if img is None:
            self.map = None
            self.cv.create_text(cw / 2, ch / 2, text="На невидимом столе сейчас пусто.\n"
                                "Когда Claude запустит там программу, она появится здесь.",
                                fill="#7d8390", font=("Segoe UI", 13), justify="center")
        else:
            s = min(cw / img.width, ch / img.height, 1.6)
            w, h = int(img.width * s), int(img.height * s)
            ox, oy = (cw - w) // 2, (ch - h) // 2
            self.map = (s, ox, oy, box)
            self.tkimg = ImageTk.PhotoImage(img.resize((max(1, w), max(1, h)), Image.LANCZOS))
            self.cv.create_image(ox, oy, image=self.tkimg, anchor="nw")
            now = time.time()
            if self.anim:
                (x0, y0), (x1, y1), t0, dur = self.anim
                p = min(1.0, (now - t0) / dur)
                p = 1 - (1 - p) ** 3  # ease-out
                self.cur = (x0 + (x1 - x0) * p, y0 + (y1 - y0) * p)
                if p >= 1:
                    self.anim = None
            keep = []
            for (rx, ry, t0) in self.ripples:
                age = now - t0
                if age < 0:
                    keep.append((rx, ry, t0))
                elif age < 0.6:
                    keep.append((rx, ry, t0))
                    cx, cy = self.to_canvas(rx, ry)
                    r = 6 + age * 70
                    width = max(1, int(4 * (1 - age / 0.6)))
                    self.cv.create_oval(cx - r, cy - r, cx + r, cy + r, outline=ACCENT, width=width)
            self.ripples = keep
            if self.cur:
                self.draw_cursor(*self.to_canvas(*self.cur))
        self.root.after(int(1000 / FPS), self.tick)

    def draw_cursor(self, x, y):
        pts = [(0, 0), (0, 22), (6, 17), (10, 27), (14, 25), (10, 16), (18, 16)]
        poly = [c for px, py in pts for c in (x + px, y + py)]
        self.cv.create_polygon([c + 2 for c in poly], fill="#000000", stipple="gray50")
        self.cv.create_polygon(poly, fill=ACCENT, outline="white", width=2)
        self.cv.create_text(x + 22, y + 26, text="Claude", anchor="nw", fill="white",
                            font=("Segoe UI", 9, "bold"))


if __name__ == "__main__":
    threading.Thread(target=capture_loop, daemon=True).start()
    v = Viewer()
    try:
        v.root.mainloop()
    finally:
        try:
            os.remove(ALIVE)
        except Exception:
            pass
