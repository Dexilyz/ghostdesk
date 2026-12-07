"""Builds the GhostDesk demo video: one calm, light, split-screen film.
  left  - "Твой экран": the user's whole screen as recorded (their mouse never moves),
  right - "Экран Claude": the window Claude is working in, even when it is hidden or covered,
          with Claude's orange caret while it types and its arrow parked where it clicked.
Title lines, big captions under the panels, an end card. Music is laid on top afterwards
(add_music.py), so the film itself is silent.
    render_video.py <film dir> <out.mp4> [mac|win]          1920x1080, 30 fps, H.264"""
import bisect
import json
import math
import os
import subprocess
import sys

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                "server", "win"))
import cursor_art  # noqa: E402  (the very arrow the real ghost cursor uses)

SRC = sys.argv[1]
OUT_MP4 = sys.argv[2]
PLATFORM = sys.argv[3] if len(sys.argv) > 3 else "mac"
MACHINE = "Один Mac." if PLATFORM == "mac" else "Один ПК."
ARROW = 22 if PLATFORM == "mac" else 21   # Claude's arrow, like the system one (points / px at 100 %)
TAGLINE = "Всё — в фоне."
VW, VH, FPS = 1920, 1080, 30
INTRO, OUTRO = 3.8, 5.0
BG = (245, 245, 247)
INK = (29, 29, 31)
GREY = (134, 134, 139)
ORANGE = (217, 119, 87)          # Claude
ORANGE_DEEP = (216, 90, 48)      # the real caret colour
PANEL_BG = (232, 232, 237)
PW, PH = 872, 490
PY = 214
PX_L, PX_R = 60, VW - 60 - PW
RADIUS = 26


def rd(name):
    p = os.path.join(SRC, name)
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()] if os.path.exists(p) else []


frames = rd("frames.jsonl")
cframes = sorted(rd("claude.jsonl"), key=lambda f: f["t"])
events = rd("events.jsonl")
ghost = rd("ghost_events.jsonl")
ft = [f["t"] for f in frames]
t_start = next(e["t"] for e in events if e["kind"] == "start") - 0.3
t_end = next(e["t"] for e in events if e["kind"] == "end")
BODY_FILM = t_end - t_start
# the person's typing is filmed slower than they type (posting keys is slow on the test machine):
# that stretch plays faster, at about 0.11 s a letter
SEGS = []
_on = None
for e in events:
    if e["kind"] == "fast" and e.get("on"):
        _on = e
    elif e["kind"] == "fast" and _on:
        a, b = _on["t"] - t_start, e["t"] - t_start
        SEGS.append((a, b, max(1.0, (b - a) / (max(1, _on.get("chars", 1)) * 0.11))))
        _on = None
BODY = BODY_FILM - sum((b - a) * (1 - 1 / sp) for a, b, sp in SEGS)


def film_at(v):
    """Video seconds into the body -> film seconds."""
    t, shift = v, 0.0
    for a, b, sp in SEGS:
        va = a - shift                      # where the stretch starts on the video clock
        vb = va + (b - a) / sp
        if t < va:
            return t + shift
        if t < vb:
            return a + (t - va) * sp
        shift += (b - a) - (b - a) / sp
    return t + shift


TOTAL = INTRO + BODY + OUTRO

try:
    from AppKit import NSScreen
    PT_W = NSScreen.mainScreen().frame().size.width
except Exception:  # noqa: BLE001  (rendering off the Mac, for tests)
    PT_W = frames[0]["w"]
SCALE = frames[0]["w"] / PT_W


# ------------------------------------------------------------------ type
def font(size, weight="regular"):
    want = {"regular": ("Regular",), "medium": ("Medium", "Regular"), "semibold": ("Semibold", "Bold"),
            "bold": ("Bold", "Semibold")}[weight]
    try:
        f = ImageFont.truetype("/System/Library/Fonts/SFNS.ttf", size)
        names = [n.decode() if isinstance(n, bytes) else n for n in f.get_variation_names()]
        for w in want:
            if w in names:
                f.set_variation_by_name(w)
                return f
        return f
    except Exception:  # noqa: BLE001
        pass
    heavy = weight in ("semibold", "bold")
    for p, idx in (("/System/Library/Fonts/HelveticaNeue.ttc", 1 if heavy else 0),
                   ("C:/Windows/Fonts/seguisb.ttf" if heavy else "C:/Windows/Fonts/segoeui.ttf", 0),
                   ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0)):
        try:
            return ImageFont.truetype(p, size, index=idx)
        except OSError:
            continue
    return ImageFont.load_default()


F_HERO = font(104, "semibold")
F_CAP = font(54, "semibold")
F_HEAD = font(30, "semibold")
F_SIDE = font(26, "regular")
F_TITLE = font(128, "bold")
F_SUB = font(44, "medium")
F_SMALL = font(30, "regular")
F_HOLD = font(30, "medium")


def ease(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def ease_out(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def mix(c1, c2, a):
    return tuple(int(round(p + (q - p) * a)) for p, q in zip(c1, c2))


def text(d, xy, s, f, color, a=1.0, anchor="mm", bg=BG):
    if a > 0.004:
        d.text(xy, s, font=f, fill=mix(bg, color, a), anchor=anchor)


# ------------------------------------------------------------------ static stage
def round_mask(w, h, r):
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, h - 1), r, fill=255)
    return m


PANEL_MASK = round_mask(PW, PH, RADIUS)


def stage():
    im = Image.new("RGB", (VW, VH), BG)
    sh = Image.new("L", (VW, VH), 0)
    ds = ImageDraw.Draw(sh)
    for x in (PX_L, PX_R):
        ds.rounded_rectangle((x + 4, PY + 22, x + PW - 4, PY + PH + 26), RADIUS, fill=70)
    sh = sh.filter(ImageFilter.GaussianBlur(26))
    im.paste(Image.new("RGB", (VW, VH), (160, 160, 170)), (0, 0), sh)
    d = ImageDraw.Draw(im)
    for x, label, dot in ((PX_L, "Твой экран", (142, 142, 147)), (PX_R, "Экран Claude", ORANGE)):
        d.ellipse((x + 4, PY - 52, x + 20, PY - 36), fill=dot)
        d.text((x + 32, PY - 44), label, font=F_HEAD, fill=INK, anchor="lm")
    return im


STAGE = stage()


# ------------------------------------------------------------------ timelines
caps = [e for e in events if e["kind"] == "caption"]
user_clicks = [e for e in events if e["kind"] == "user_click"]
_ghost_art = {}


def ghost_arrow(im, x, y, height, press=0.0):
    """Paste Claude's real cursor art with its tip at (x, y)."""
    key = (int(round(height)), round(press, 1))
    if key not in _ghost_art:
        _ghost_art[key] = cursor_art.render(key[0], press=key[1])
    art, hot = _ghost_art[key]
    im.paste(art, (int(round(x - hot[0])), int(round(y - hot[1]))), art)
wins = [e for e in events if e["kind"] == "claude_win"]
carets = sorted([dict(e, t=e["t"]) for e in events if e["kind"] == "claude_caret"] +
                [dict(e, t=e["ts"], wid=e.get("hwnd")) for e in ghost if e["kind"] == "caret"],
                key=lambda e: e["t"])
moves = [dict(e, t=e["ts"], wid=e.get("hwnd")) for e in ghost if e["kind"] in ("move", "click")]
caret_t = [c["t"] for c in carets]


def camera(t):
    """(cx, cy, zoom) in frame pixels for the user's panel, eased between caption focuses."""
    fw, fh = frames[0]["w"], frames[0]["h"]
    prev = (fw / 2, fh / 2, 1.0)
    for c in caps:
        if t < c["t"]:
            break
        tgt = (c["focus"][0] * SCALE, c["focus"][1] * SCALE, c["zoom"])
        k = ease((t - c["t"]) / 1.6)
        prev = tuple(a + (b - a) * k for a, b in zip(prev, tgt))
    return prev


def captions_at(t):
    """[(text, alpha, rise)] - the current caption fading/rising in, the previous one fading out."""
    out = []
    for i, c in enumerate(caps):
        nxt = caps[i + 1]["t"] if i + 1 < len(caps) else t_end + 0.2
        start = c["t"] + (0.3 if i else 0.0)              # the old line leaves first, then the new one rises
        if start <= t < nxt + 0.3:
            a_in = ease_out((t - start) / 0.6)
            a_out = 1 - ease((t - nxt) / 0.3) if t >= nxt else 1.0
            out.append((c["text"], a_in * a_out, (1 - a_in) * 22))
    return out


def win_at(t):
    """(current claude_win event, previous one, crossfade 0..1)"""
    cur = prev = None
    for e in wins:
        if e["t"] <= t:
            prev, cur = cur, e
    k = ease((t - cur["t"]) / 0.6) if cur else 1.0
    return cur, prev, k


# ------------------------------------------------------------------ images
_cache = {}


def load(path):
    if path not in _cache:
        if len(_cache) > 24:
            _cache.pop(next(iter(_cache)))
        _cache[path] = Image.open(path).convert("RGB")
    return _cache[path]


_black = {}


def is_black(path):
    """A frame grabbed while the screen redrew (a window going full screen): all black, skip it."""
    if path not in _black:
        _black[path] = load(path).resize((32, 18)).convert("L").getextrema()[1] < 24
    return _black[path]


def blended(lst, times, t, folder):
    i = max(0, bisect.bisect_right(times, t) - 1)
    while i > 0 and is_black(os.path.join(SRC, folder, lst[i]["f"])):
        i -= 1
    f = lst[i]
    img = load(os.path.join(SRC, folder, f["f"]))
    if (i + 1 < len(lst) and lst[i + 1]["t"] > f["t"]
            and not is_black(os.path.join(SRC, folder, lst[i + 1]["f"]))):
        k = (t - f["t"]) / (lst[i + 1]["t"] - f["t"])
        if 0.12 < k < 0.88:
            img = Image.blend(img, load(os.path.join(SRC, folder, lst[i + 1]["f"])), k)
    return img, f


def mouse_arrow(d, x, y, s=1.0, fill=(0, 0, 0), edge=(255, 255, 255)):
    p = [(0, 0), (0, 26), (6, 20), (11, 31), (16, 29), (11, 18), (19, 18)]
    pts = [(x + px * s, y + py * s) for px, py in p]
    d.polygon(pts, fill=fill)
    d.line(pts + [pts[0]], fill=edge, width=max(1, round(1.6 * s)), joint="curve")


def user_panel(t):
    img, f = blended(frames, ft, t, "frames")
    img = img.copy()
    d0 = ImageDraw.Draw(img)
    for c in user_clicks:                       # the person's own click: a soft ring
        q = (t - c["t"]) / 0.6
        if 0 <= q < 1:
            r = (10 + 40 * ease_out(q)) * SCALE
            x, y = c["x"] * SCALE, c["y"] * SCALE
            d0.ellipse((x - r, y - r, x + r, y + r), outline=mix((255, 255, 255), (40, 40, 40), q), width=max(3, round(4 * SCALE)))
    mouse_arrow(d0, f["mx"] * SCALE, f["my"] * SCALE, SCALE)
    cx, cy, z = camera(t)
    cw = img.width / z
    ch = cw * PH / PW
    if ch > img.height / z:
        ch = img.height / z
        cw = ch * PW / PH
    x0 = min(max(0, cx - cw / 2), img.width - cw)
    y0 = min(max(0, cy - ch / 2), img.height - ch)
    return img.resize((PW, PH), Image.LANCZOS, box=(x0, y0, x0 + cw, y0 + ch))


cby = {}
for f in cframes:
    cby.setdefault(f["wid"], []).append(f)
cbt = {w: [f["t"] for f in lst] for w, lst in cby.items()}
_shadow = {}


def window_shadow(w, h):
    key = (w, h)
    if key not in _shadow:
        m = Image.new("L", (w + 120, h + 120), 0)
        ImageDraw.Draw(m).rounded_rectangle((60, 74, w + 60, h + 74), 16, fill=95)
        _shadow[key] = m.filter(ImageFilter.GaussianBlur(22))
    return _shadow[key]


def placeholder(t):
    im = Image.new("RGB", (PW, PH), PANEL_BG)
    d = ImageDraw.Draw(im)
    pulse = 0.5 + 0.5 * math.sin(t * 2.4)
    r = 9 + 3 * pulse
    d.ellipse((PW / 2 - r, PH / 2 - 44 - r, PW / 2 + r, PH / 2 - 44 + r), fill=mix(PANEL_BG, ORANGE, 0.55 + 0.45 * pulse))
    got = any(e["kind"] == "task" and e["t"] <= t for e in events)
    text(d, (PW / 2, PH / 2 + 12), "Задача получена" if got else "Claude ждёт задачу", F_HOLD,
         INK if got else GREY, bg=PANEL_BG)
    return im


def caret_focus(wid, t):
    """Where Claude is writing (screen points), smoothed over the last second; None before it starts."""
    i = bisect.bisect_right(caret_t, t)
    pts = [c for c in carets[max(0, i - 40):i] if c.get("wid") == wid and t - c["t"] < 1.2]
    if not pts:
        pts = [c for c in carets[:i] if c.get("wid") == wid][-1:]
    if not pts:
        return None
    return sum(c["x"] for c in pts) / len(pts), sum(c["y"] + c["h"] / 2 for c in pts) / len(pts)


_focus = {}


def claude_content(wev, t):
    """The window Claude works in: a fixed, readable frame on its top-left part.
    Its caret and arrow are drawn on top."""
    if not wev or wev["wid"] not in cby:
        return placeholder(t)
    wid = wev["wid"]
    lst, times = cby[wid], cbt[wid]
    img, f = blended(lst, times, max(t, times[0]), "claude")
    rx, ry, rw, rh = f["rect"]
    ppt = f["w"] / max(1, rw)                                  # image pixels per screen point
    W, H = img.size
    # wide box: the whole window with a margin
    bw0 = max(W / 0.88, H / 0.86 * PW / PH)
    wide = (W / 2 - bw0 / 2, H / 2 - bw0 * PH / PW / 2, bw0)
    # close box: ~430 pt of the window across, left edge on the text, centred on the caret's line
    bw1 = min(W, 430 * ppt)
    bh1 = bw1 * PH / PW
    fc = caret_focus(wid, t)
    if fc is None:
        fy = 90 * ppt
    else:
        fy = (fc[1] - ry) * ppt
    prev = _focus.get(wid, fy)
    fy = prev + (fy - prev) * 0.12                             # glide, never jump between lines
    _focus[wid] = fy
    close = (0.0, min(max(0.0, fy - bh1 * 0.45), max(0.0, H - bh1)), bw1)
    q = 1.0   # a fixed frame on the top of the window, so the text is readable; it never moves
    close = (0.0, 0.0, min(W, 560 * ppt))
    bx, by, bw = (a + (b - a) * q for a, b in zip(wide, close))
    s = PW / bw
    im = Image.new("RGB", (PW, PH), PANEL_BG)
    # visible part of the window
    vx0, vy0 = max(0.0, bx), max(0.0, by)
    vx1, vy1 = min(W, bx + bw), min(H, by + bw * PH / PW)
    if vx1 > vx0 and vy1 > vy0:
        dw, dh = max(1, round((vx1 - vx0) * s)), max(1, round((vy1 - vy0) * s))
        ox, oy = round((vx0 - bx) * s), round((vy0 - by) * s)
        part = img.resize((dw, dh), Image.LANCZOS, box=(vx0, vy0, vx1, vy1))
        if q < 0.98:
            r = max(6, round(11 * ppt * s))
            shadow = Image.new("L", (dw + 120, dh + 120), 0)
            ImageDraw.Draw(shadow).rounded_rectangle((60, 72, dw + 60, dh + 72), r, fill=round(90 * (1 - q)))
            im.paste(Image.new("RGB", shadow.size, (150, 150, 160)), (ox - 60, oy - 60),
                     shadow.filter(ImageFilter.GaussianBlur(20)))
            im.paste(part, (ox, oy), round_mask(dw, dh, r))
        else:
            im.paste(part, (ox, oy))
    d = ImageDraw.Draw(im)
    k = ppt * s

    def at(x, y):
        return ((x - rx) * ppt - bx) * s, ((y - ry) * ppt - by) * s

    # Claude's arrow: glides to where it clicks, then stays put while the text is typed
    mv = [m for m in moves if m.get("wid") == wid and m["t"] <= t]
    if mv:
        last = mv[-1]
        prv = mv[-2] if len(mv) > 1 else None
        dur = max(0.05, last.get("dur", 0.3))
        a = ease((t - last["t"]) / dur)
        x0, y0 = (prv["x"], prv["y"]) if prv else (last["x"] + 60, last["y"] + 50)
        gx, gy = x0 + (last["x"] - x0) * a, y0 + (last["y"] - y0) * a
        for c in [m for m in mv if m["kind"] == "click" and t - m["t"] < 0.5]:
            qq = (t - c["t"]) / 0.5
            cxp, cyp = at(c["x"], c["y"])
            rr = 8 + 34 * ease_out(qq)
            d.ellipse((cxp - rr, cyp - rr, cxp + rr, cyp + rr), outline=mix(PANEL_BG, ORANGE, 1 - qq), width=3)
        ax_, ay_ = at(gx, gy)
        press = 0.0
        for c in mv:
            if c["kind"] == "click" and 0 <= t - c["t"] < 0.28:
                press = math.sin(math.pi * (t - c["t"]) / 0.28)
        ghost_arrow(im, ax_, ay_, ARROW * k, press)   # as tall as on screen, at the panel's scale

    # Claude's caret: solid while typing, blinks for a moment after, then gone
    i = bisect.bisect_right(caret_t, t) - 1
    while i >= 0 and carets[i].get("wid") != wid:
        i -= 1
    if i >= 0 and t - carets[i]["t"] < 3.0:
        c = carets[i]
        idle = t - c["t"]
        if idle < 0.5 or (idle - 0.5) % 1.06 < 0.53:
            x, y = at(c["x"], c["y"])
            h = c["h"] * k
            w = max(3, round(1.6 * k))
            d.rounded_rectangle((x - w / 2, y, x + w / 2, y + h), w / 2, fill=ORANGE_DEEP)
    return im

def claude_panel(t):
    cur, prev, k = win_at(t)
    seg = cur["t"] if cur else t_start
    z = 1.0 + 0.02 * ease((t - seg - 3.0) / 9.0)       # a slow drift on top of the push-in
    now = claude_content(cur, t)
    if k < 1 and prev is not None:
        now = Image.blend(claude_content(prev, t), now, k)
    elif k < 1:
        now = Image.blend(placeholder(t), now, k)
    if z > 1.0005:
        cw, ch = PW / z, PH / z
        now = now.resize((PW, PH), Image.BICUBIC, box=((PW - cw) / 2, (PH - ch) / 2, (PW + cw) / 2, (PH + ch) / 2))
    return now, cur, prev, k


def body(t):
    im = STAGE.copy()
    im.paste(user_panel(t), (PX_L, PY), PANEL_MASK)
    cp, cur, prev, k = claude_panel(t)
    im.paste(cp, (PX_R, PY), PANEL_MASK)
    d = ImageDraw.Draw(im)
    # what Claude is looking at, top right above its panel
    if cur:
        text(d, (PX_R + PW - 4, PY - 44), cur["label"], F_SIDE, GREY, ease(k * 2 - 1) if prev else k, anchor="rm")
    if prev and k < 1:
        text(d, (PX_R + PW - 4, PY - 44), prev["label"], F_SIDE, GREY, 1 - ease(k * 2), anchor="rm")
    for s, a, rise in captions_at(t):
        text(d, (VW / 2, PY + PH + 150 + rise), s, F_CAP, INK, a)
    return im


# ------------------------------------------------------------------ title and end card
def intro(tt):
    im = Image.new("RGB", (VW, VH), BG)
    d = ImageDraw.Draw(im)
    out = 1 - ease((tt - (INTRO - 1.0)) / 0.55)
    for i, (s, col, at) in enumerate(((MACHINE, INK, 0.35), ("Два экрана.", ORANGE_DEEP, 1.15))):
        a = ease_out((tt - at) / 0.8) * out
        text(d, (VW / 2, VH / 2 - 62 + i * 128 + (1 - ease_out((tt - at) / 0.8)) * 26), s, F_HERO, col, a)
    return im


def claude_mark(d, cx, cy, s, a):
    p = [(0, 0), (0, 26), (6, 20), (11, 31), (16, 29), (11, 18), (19, 18)]
    d.polygon([(cx - 9.5 * s + x * s, cy - 15.5 * s + y * s) for x, y in p], fill=mix(BG, ORANGE, a))


def outro(tt):
    im = Image.new("RGB", (VW, VH), BG)
    d = ImageDraw.Draw(im)

    def a(at, dur=0.7):
        return ease_out((tt - at) / dur)

    claude_mark(d, VW / 2, VH / 2 - 250 + (1 - a(0.2)) * 20, 3.4, a(0.2))
    text(d, (VW / 2, VH / 2 - 70 + (1 - a(0.45)) * 24), "GhostDesk", F_TITLE, INK, a(0.45))
    text(d, (VW / 2, VH / 2 + 50 + (1 - a(0.9)) * 18), TAGLINE, F_SUB, GREY, a(0.9))
    text(d, (VW / 2, VH / 2 + 160), "Windows  ·  macOS", F_SMALL, INK, a(1.5))
    text(d, (VW / 2, VH / 2 + 212), "github.com/Dexilyz/ghostdesk", F_SMALL, ORANGE_DEEP, a(1.8))
    return im


def zoomed(img, z):
    """Scale the whole frame about its centre over the plain background (for the reveal)."""
    if abs(z - 1) < 1e-3:
        return img
    w, h = round(VW * z), round(VH * z)
    small = img.resize((w, h), Image.BICUBIC)
    out = Image.new("RGB", (VW, VH), BG)
    out.paste(small, ((VW - w) // 2, (VH - h) // 2))
    return out


# ------------------------------------------------------------------ encode
ff = imageio_ffmpeg.get_ffmpeg_exe()
enc = subprocess.Popen([ff, "-y", "-loglevel", "error",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{VW}x{VH}", "-r", str(FPS), "-i", "-",
                        "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", OUT_MP4],
                       stdin=subprocess.PIPE)
REVEAL = 0.9
n = int(TOTAL * FPS)
blank = Image.new("RGB", (VW, VH), BG)
for i in range(n):
    tt = i / FPS
    if tt < INTRO - 0.35:
        img = intro(tt)
    elif tt < INTRO - 0.35 + REVEAL:                      # the two screens rise into place
        q = ease((tt - (INTRO - 0.35)) / REVEAL)
        b = zoomed(body(t_start + film_at(max(0.0, tt - INTRO))), 0.965 + 0.035 * q)
        img = Image.blend(blank, b, q)
    elif tt < INTRO + BODY:
        img = body(t_start + film_at(tt - INTRO))
    elif tt < INTRO + BODY + 0.8:                          # and settle away
        q = ease((tt - INTRO - BODY) / 0.8)
        img = Image.blend(zoomed(body(t_end), 1 - 0.02 * q), blank, q)
    else:
        img = outro(tt - INTRO - BODY - 0.8)
    enc.stdin.write(img.tobytes())
    if i % 150 == 0:
        print(f"{i}/{n}", flush=True)
enc.stdin.close()
enc.wait()
print("video", OUT_MP4, round(TOTAL, 1), "s")
