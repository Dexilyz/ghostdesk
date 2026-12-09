"""The card on the window Claude works in: at its top-left, a spinning orange asterisk and a
line saying what Claude is doing right now ("Пишу: ...", "Нажимаю «Сохранить»").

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

    def _spinner(self, size, t):
        """An orange asterisk that turns and breathes, like a mind at work."""
        from PIL import Image, ImageDraw
        k = 4                                          # drawn big, scaled down: smooth edges
        S = size * k
        img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        c = S / 2
        rot = t * 2.2                                  # radians per second
        arms = 6
        for i in range(arms):
            a = rot + i * math.pi * 2 / arms
            # every arm stretches and shrinks a little, out of step with the others
            ln = S * (0.30 + 0.12 * (0.5 + 0.5 * math.sin(t * 5.0 + i * 1.7)))
            wdt = S * 0.085
            x1, y1 = c + math.cos(a) * ln, c + math.sin(a) * ln
            d.line((c, c, x1, y1), fill=ACCENT + (255,), width=int(wdt * 2))
            d.ellipse((x1 - wdt, y1 - wdt, x1 + wdt, y1 + wdt), fill=ACCENT + (255,))
        d.ellipse((c - S * 0.1, c - S * 0.1, c + S * 0.1, c + S * 0.1), fill=ACCENT + (255,))
        return img.resize((size, size), Image.LANCZOS)

    def _draw_card(self, t):
        from PIL import Image, ImageChops, ImageDraw
        s = self.s
        f_text = _font(round(13.5 * s))
        text = self.text or "Работаю"
        maxw = round(460 * s)
        pad, spin, gap = round(12 * s), round(18 * s), round(9 * s)
        h = round(38 * s)
        room = maxw - pad * 2 - spin - gap
        if f_text.getlength(text) > room:
            while text and f_text.getlength(text + "…") > room:
                text = text[:-1]
            text += "…"
        tw = int(f_text.getlength(text)) + 2
        w = pad * 2 + spin + gap + tw
        sh = round(8 * s)                              # room for the soft shadow
        img = Image.new("RGBA", (w + sh * 2, h + sh * 2), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        for i in range(sh, 0, -1):
            d.rounded_rectangle((sh - i, sh - i + 2, sh + w + i, sh + h + i + 2), round(12 * s) + i,
                                fill=(0, 0, 0, int(16 * (1 - i / sh) ** 1.5)))
        d.rounded_rectangle((sh, sh, sh + w, sh + h), round(12 * s), fill=CARD_BG + (250,),
                            outline=(225, 221, 210, 255), width=1)
        img.alpha_composite(self._spinner(spin, t), (sh + pad, sh + (h - spin) // 2))
        # the text, with a band of light running across it
        tx, ty = sh + pad + spin + gap, sh + (h - round(19 * s)) // 2
        mask = Image.new("L", img.size, 0)
        ImageDraw.Draw(mask).text((tx, ty), text, font=f_text, fill=255)
        band = Image.new("L", img.size, 0)
        bd = ImageDraw.Draw(band)
        span = tw + round(160 * s)
        bx = tx - round(80 * s) + (t * 0.55 % 1.0) * span
        bw = round(46 * s)
        for i in range(-bw, bw + 1, 2):
            bd.line((bx + i, 0, bx + i, img.height), fill=int(255 * (1 - abs(i) / bw) ** 2), width=2)
        base = Image.new("RGBA", img.size, CARD_SUB + (255,))
        lit = Image.new("RGBA", img.size, ACCENT + (255,))
        txt = Image.composite(lit, base, band)
        txt.putalpha(mask)
        img.alpha_composite(txt)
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
        now = time.time()
        ckey = (self.text, int(now * 30), l, t)
        if ckey != self._card_key:                     # about 30 frames a second
            img = self._draw_card(now)
            sh = round(8 * self.s)
            self._blit(self.card, img, l + round(10 * self.s) - sh, t + round(46 * self.s) - sh, "card")
            self._card_key = ckey
        self._stack(self.card, target, ours)
        self.shown = True
