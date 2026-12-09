"""The frame around the window Claude works in: a warm orange outline and, at the bottom of the
window, a small card saying what Claude is doing right now ("Claude · Пишу: ...").

It is stacked right above that window, so it is only seen when the user looks at that window
(their own windows on top cover it), and it is click-through: the window under it works as usual."""
import ctypes
import ctypes.wintypes as wt
import math
import os
import time

user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
dwmapi = ctypes.windll.dwmapi

ACCENT = (217, 119, 87)        # Claude's warm orange
CARD_BG = (250, 249, 245)      # ivory
CARD_TEXT = (31, 30, 29)
CARD_SUB = (94, 93, 89)
ACTIVE = 10.0                  # seconds after Claude's last step that the frame stays
FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")


def _font(size, bold=False):
    from PIL import ImageFont
    for name in (("seguisb.ttf", "segoeuib.ttf") if bold else ("segoeui.ttf",)):
        try:
            return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
        except OSError:
            continue
    return ImageFont.load_default()


def visual_rect(hwnd):
    """The window as it is drawn (GetWindowRect includes Windows 11's invisible resize borders)."""
    r = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


class Frame:
    def __init__(self, ghost, make_window, to_bitmap, scale):
        self.g = ghost
        self.to_bitmap = to_bitmap
        self.s = scale
        self.border = make_window("Claude frame")
        self.card = make_window("Claude status")
        self.text = ""
        self._border_key = None
        self._card_key = None
        self._bmps = {}
        self.shown = False

    # ---- what Claude is doing ----
    def status(self, text):
        text = " ".join((text or "").split())
        if text:
            self.text = text

    # ---- drawing ----
    def _blit(self, hwnd, img, x, y, slot):
        hbmp, w, h = self.to_bitmap(img)
        old = gdi32.SelectObject(self.g.mem_dc, hbmp)
        blend = (ctypes.c_ubyte * 4)(0, 0, 255, 1)
        ptd, sz, pts = wt.POINT(x, y), wt.SIZE(w, h), wt.POINT(0, 0)
        user32.UpdateLayeredWindow(hwnd, self.g.screen_dc, ctypes.byref(ptd), ctypes.byref(sz),
                                   self.g.mem_dc, ctypes.byref(pts), 0, ctypes.byref(blend), 2)
        gdi32.SelectObject(self.g.mem_dc, old)
        if self._bmps.get(slot):
            gdi32.DeleteObject(self._bmps[slot])
        self._bmps[slot] = hbmp

    def _draw_border(self, w, h, maximized):
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        rad = 0 if maximized else round(8 * self.s)
        line = max(2, round(2.5 * self.s))
        glow = round(10 * self.s)
        for i in range(glow, 0, -1):                 # a soft glow inside the edge
            a = int(70 * (1 - i / glow) ** 2)
            d.rounded_rectangle((i, i, w - 1 - i, h - 1 - i), max(0, rad - i), outline=ACCENT + (a,), width=1)
        d.rounded_rectangle((0, 0, w - 1, h - 1), rad, outline=ACCENT + (255,), width=line)
        return img

    def _draw_card(self, pulse):
        from PIL import Image, ImageDraw
        s = self.s
        f_name, f_text = _font(round(13 * s), bold=True), _font(round(13 * s))
        name, text = "Claude", self.text or "работает"
        maxw = round(520 * s)
        pad, dot, gap = round(14 * s), round(9 * s), round(9 * s)
        h = round(38 * s)
        tw = lambda t, f: f.getlength(t)  # noqa: E731
        room = maxw - pad * 2 - dot - gap * 2 - tw(name, f_name)
        if tw(text, f_text) > room:
            while text and tw(text + "…", f_text) > room:
                text = text[:-1]
            text += "…"
        w = int(pad * 2 + dot + gap * 2 + tw(name, f_name) + tw(text, f_text)) + 2
        sh = round(6 * s)                              # room for the shadow
        img = Image.new("RGBA", (w + sh * 2, h + sh * 2), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        for i in range(sh, 0, -1):
            d.rounded_rectangle((sh - i, sh - i + 2, sh + w + i, sh + h + i + 2), h / 2 + i,
                                fill=(0, 0, 0, int(14 * (1 - i / sh))))
        d.rounded_rectangle((sh, sh, sh + w, sh + h), h / 2, fill=CARD_BG + (255,),
                            outline=ACCENT + (255,), width=max(1, round(1.5 * s)))
        cx, cy = sh + pad + dot / 2, sh + h / 2
        ring = dot / 2 + pulse * 4 * s                 # a breathing ring around the dot
        halo = Image.new("RGBA", img.size, (0, 0, 0, 0))   # blended, not punched through the card
        ImageDraw.Draw(halo).ellipse((cx - ring, cy - ring, cx + ring, cy + ring),
                                     fill=ACCENT + (int(110 * (1 - pulse)),))
        img.alpha_composite(halo)
        d = ImageDraw.Draw(img)
        d.ellipse((cx - dot / 2, cy - dot / 2, cx + dot / 2, cy + dot / 2), fill=ACCENT + (255,))
        x = sh + pad + dot + gap
        ty = cy - round(9.5 * s)
        d.text((x, ty), name, font=f_name, fill=CARD_TEXT + (255,))
        x += tw(name, f_name) + gap
        d.text((x, ty), text, font=f_text, fill=CARD_SUB + (255,))
        return img

    # ---- per frame ----
    def hide(self):
        if self.shown:
            user32.ShowWindow(self.border, 0)
            user32.ShowWindow(self.card, 0)
            self.shown = False

    def _stack(self, hwnd, target, ours):
        """Right above the target: below the first window above it that is not ours."""
        above = user32.GetWindow(target, 3)
        while above and above in ours:
            above = user32.GetWindow(above, 3)
        if above and (user32.GetWindowLongW(above, -20) & 0x8) and not (user32.GetWindowLongW(target, -20) & 0x8):
            above = 0                                  # only topmost windows above: go to the top
        insert = wt.HWND(above) if above else wt.HWND(0)
        user32.SetWindowPos(hwnd, insert, 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)

    def place(self, target, ours):
        g = self.g
        if (g.replay or not target or not user32.IsWindow(target) or not user32.IsWindowVisible(target)
                or user32.IsIconic(target) or time.time() - g.last_event > ACTIVE):
            return self.hide()
        l, t, r, b = visual_rect(target)
        w, h = r - l, b - t
        if w < 120 or h < 80:
            return self.hide()
        maximized = bool(user32.IsZoomed(target))
        key = (l, t, w, h, maximized)
        if key != self._border_key:
            self._blit(self.border, self._draw_border(w, h, maximized), l, t, "border")
            self._border_key = key
        pulse = (math.sin(time.time() * 3.2) + 1) / 2
        ckey = (self.text, round(pulse * 8), l, t, w, h)
        if ckey != self._card_key:
            img = self._draw_card(pulse)
            cx = l + (w - img.width) // 2
            cy = b - img.height - round(14 * self.s)
            self._blit(self.card, img, cx, cy, "card")
            self._card_key = ckey
        self._stack(self.border, target, ours)
        self._stack(self.card, target, ours)
        self.shown = True
