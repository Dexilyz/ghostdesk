"""Claude's ghost cursor art.

A rounded orange arrow, tip top-left, left edge vertical. The shape is exactly symmetric about
its axis (the line from the tip through the middle of the bottom), and the bottom edge curves
deep up toward the tip. The image is drawn from a signed distance field: every corner gets the
same radius and the outline the same thickness everywhere, with clean anti-aliased edges."""
import math

import numpy as np
from PIL import Image, ImageFilter

FILL = np.array([255, 122, 0], dtype=np.float32)
EDGE = np.array([194, 62, 0], dtype=np.float32)

HALF_ANGLE = math.radians(24)   # angle between each side and the axis
AXIS = math.radians(90) - HALF_ANGLE  # left side is vertical
NOTCH = 0.36                    # how deep the bottom curves up, as a share of the side length


def core_polygon(L):
    """Sharp core outline (before rounding), tip at (0, 0). Returns an Nx2 array."""
    a1, a2 = AXIS + HALF_ANGLE, AXIS - HALF_ANGLE
    A = np.array([L * math.cos(a1), L * math.sin(a1)])  # bottom-left corner
    B = np.array([L * math.cos(a2), L * math.sin(a2)])  # right corner
    depth = L * math.cos(HALF_ANGLE) * (1 - NOTCH)       # control point on the axis
    C = np.array([depth * math.cos(AXIS), depth * math.sin(AXIS)])
    t = np.linspace(0, 1, 80)[:, None]
    curve = (1 - t) ** 2 * A + 2 * (1 - t) * t * C + t ** 2 * B
    return np.vstack([[0.0, 0.0], curve])


def _signed_distance(px, poly):
    """Signed distance from points px (M x 2) to closed polygon poly (N x 2): < 0 inside."""
    a = poly
    b = np.roll(poly, -1, axis=0)
    ab = b - a
    d = np.full(len(px), np.inf)
    inside = np.zeros(len(px), dtype=bool)
    for i in range(len(a)):
        ap = px - a[i]
        t = np.clip((ap @ ab[i]) / (ab[i] @ ab[i]), 0, 1)
        proj = a[i] + t[:, None] * ab[i]
        d = np.minimum(d, np.hypot(*(px - proj).T))
        # even-odd ray cast to the right
        yi, yj = a[i][1], b[i][1]
        cond = (yi > px[:, 1]) != (yj > px[:, 1])
        xcross = a[i][0] + (px[:, 1] - yi) * (b[i][0] - a[i][0]) / ((yj - yi) or 1e-12)
        inside ^= cond & (px[:, 0] < xcross)
    return np.where(inside, -d, d)


def render(height=30, press=0.0, fill=None, edge=None, shadow=True):
    """Returns (RGBA image, hotspot). press 0..1 squeezes the arrow a little (click feedback)."""
    s = 1.0 - 0.15 * press
    R = height * 0.15     # corner radius of the outer edge
    E = height * 0.085    # outline thickness
    L = (height - 2 * R) / math.sin(AXIS + HALF_ANGLE) * s
    poly = core_polygon(L)
    pad = R + 3 + height * 0.14
    minx, miny = poly.min(0)
    poly = poly - [minx, miny] + pad
    w = int(math.ceil(poly[:, 0].max() + pad + 2))
    h = int(math.ceil(poly[:, 1].max() + pad + 3))
    ys, xs = np.mgrid[0:h, 0:w]
    pts = np.stack([xs.ravel() + 0.5, ys.ravel() + 0.5], axis=1)
    sd = _signed_distance(pts, poly).reshape(h, w)
    outer = np.clip(R - sd + 0.5, 0, 1)         # whole cursor incl. outline
    inner = np.clip((R - E) - sd + 0.5, 0, 1)   # orange fill
    fill_c = FILL if fill is None else np.array(fill, dtype=np.float32)
    edge_c = EDGE if edge is None else np.array(edge, dtype=np.float32)
    rgb = edge_c * (1 - inner[..., None]) + fill_c * inner[..., None]
    sh_a = np.zeros_like(outer)
    if shadow:  # soft drop shadow under it
        sh = Image.fromarray((outer * 120).astype(np.uint8)).filter(ImageFilter.GaussianBlur(height * 0.06))
        dx, dy = max(1, round(height * 0.04)), max(1, round(height * 0.06))
        sh_a[dy:, dx:] = (np.asarray(sh, dtype=np.float32) / 255)[:-dy, :-dx]
    a = outer + sh_a * (1 - outer)
    col = np.where(a[..., None] > 0, rgb * outer[..., None] / np.maximum(a[..., None], 1e-6), 0)
    img = np.dstack([col, a * 255]).clip(0, 255).astype(np.uint8)
    # hotspot: the outermost point of the rounded tip, along the axis
    tip = poly[0] - R * 0.7 * np.array([math.cos(AXIS), math.sin(AXIS)])
    return Image.fromarray(img, "RGBA"), (int(round(tip[0])), int(round(tip[1])))


IDLE_FILL, IDLE_EDGE = (168, 174, 184), (92, 98, 108)
LIVE_DOT = (52, 211, 120)


def icon_image(size, working):
    """Taskbar button picture, size x size. Idle: grey cursor. Working: orange cursor + green dot."""
    from PIL import ImageDraw
    big = size * 4  # draw big, shrink for crisp small icons
    if working:
        cur, _ = render(int(big * 0.98), shadow=False)
    else:
        cur, _ = render(int(big * 0.98), fill=IDLE_FILL, edge=IDLE_EDGE, shadow=False)
    bb = cur.getbbox()
    cur = cur.crop(bb)
    canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    k = min(big / cur.width, big / cur.height) * (0.96 if working else 0.9)
    cur = cur.resize((max(1, int(cur.width * k)), max(1, int(cur.height * k))), Image.LANCZOS)
    canvas.alpha_composite(cur, ((big - cur.width) // 2 - big // 14, (big - cur.height) // 2))
    if working:  # "live" dot, top-right, with a dark ring so it reads on any taskbar colour
        r = big * 0.2
        cx, cy = big - r - big * 0.02, r + big * 0.02
        d = ImageDraw.Draw(canvas)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(20, 24, 30, 255))
        r2 = r * 0.72
        d.ellipse((cx - r2, cy - r2, cx + r2, cy + r2), fill=LIVE_DOT + (255,))
    return canvas.resize((size, size), Image.LANCZOS)


def save_icons(folder):
    """Writes idle.ico and working.ico (16..64 px) into folder; returns their paths."""
    import os
    os.makedirs(folder, exist_ok=True)
    out = {}
    for name, working in (("idle", False), ("working", True)):
        sizes = [16, 20, 24, 32, 40, 48, 64]
        frames = [icon_image(s, working) for s in sizes]
        p = os.path.join(folder, f"{name}.ico")
        frames[-1].save(p, format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
        out[name] = p
    return out


if __name__ == "__main__" and "--icons" in __import__("sys").argv:
    import sys
    sheet = Image.new("RGBA", (420, 190), (0, 0, 0, 0))
    for row, (bg, y) in enumerate((((32, 32, 32, 255), 0), ((243, 243, 243, 255), 95))):
        band = Image.new("RGBA", (420, 95), bg)
        x = 12
        for working in (False, True):
            for s in (20, 24, 32):
                band.alpha_composite(icon_image(s, working), (x, (95 - s) // 2))
                x += s + 18
            x += 20
        sheet.alpha_composite(band, (0, y))
    big = sheet.resize((sheet.width * 2, sheet.height * 2), Image.NEAREST)
    big.save(sys.argv[-1])
    sys.exit()

if __name__ == "__main__":
    import sys
    big, _ = render(320)
    sheet = Image.new("RGBA", (big.width + 230, max(big.height, 200) + 20), (40, 44, 52, 255))
    sheet.alpha_composite(big, (10, 10))
    for i, hh in enumerate((24, 30, 38)):
        sheet.alpha_composite(render(hh)[0], (big.width + 40 + i * 60, 40))
    sheet.alpha_composite(render(30, press=1)[0], (big.width + 100, 120))
    light = Image.new("RGBA", (220, 70), (245, 245, 245, 255))
    for i, hh in enumerate((24, 30, 38)):
        light.alpha_composite(render(hh)[0], (15 + i * 65, 12))
    sheet.alpha_composite(light, (big.width + 5, 190))
    sheet.save(sys.argv[1] if len(sys.argv) > 1 else "cursor_preview.png")
