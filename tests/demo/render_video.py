"""Builds the GhostDesk demo video from the recorded frames and the scenario's events:
title card, smooth camera moves toward what matters, the user's real mouse drawn in (it never
moves), the picture of Claude's hidden window as a corner inset, Russian captions with fades,
end card. 1920x1080, 30 fps, H.264."""
import bisect
import json
import os
import subprocess
import sys

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SRC = sys.argv[1]
OUT_MP4 = sys.argv[2]
VW, VH, FPS = 1920, 1080, 30
INTRO, OUTRO, XF = 3.2, 3.6, 0.6
BG = (20, 20, 19)
ORANGE = (216, 90, 48)

frames = [json.loads(x) for x in open(os.path.join(SRC, "frames.jsonl"))]
events = [json.loads(x) for x in open(os.path.join(SRC, "events.jsonl"))]
ft = [f["t"] for f in frames]
t_start = next(e["t"] for e in events if e["kind"] == "start") - 0.4
t_end = next(e["t"] for e in events if e["kind"] == "end")


def font(size, bold=False):
    for p in (["/System/Library/Fonts/HelveticaNeue.ttc"] +
              ["/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"]):
        try:
            return ImageFont.truetype(p, size, index=1 if (bold and p.endswith(".ttc")) else 0)
        except OSError:
            continue
    return ImageFont.load_default()


F_CAP, F_TITLE, F_SUB, F_LBL = font(40), font(110, True), font(42), font(26)

# screen points -> frame pixels (Retina gives 2x)
from AppKit import NSScreen  # noqa: E402
PT_W = NSScreen.mainScreen().frame().size.width
SCALE = frames[0]["w"] / PT_W


def smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


# ------------------------------------------------------------------ timelines
caps = [e for e in events if e["kind"] == "caption"]
pips = [e for e in events if e["kind"] in ("pip", "pip_off")]


def camera(t):
    """(cx, cy, zoom) in frame pixels, eased between caption focuses over 1.4 s."""
    fw, fh = frames[0]["w"], frames[0]["h"]
    prev = (fw / 2, fh / 2, 1.0)
    for c in caps:
        tgt = (c["focus"][0] * SCALE, c["focus"][1] * SCALE, c["zoom"])
        if t < c["t"]:
            break
        k = smooth((t - c["t"]) / 1.4)
        cur = tuple(a + (b - a) * k for a, b in zip(prev, tgt))
        prev = cur if k < 1 else tgt
    return prev


def caption_at(t):
    cur = None
    for i, c in enumerate(caps):
        if c["t"] <= t:
            nxt = caps[i + 1]["t"] if i + 1 < len(caps) else t_end + 0.3
            cur = (c["text"], min(1.0, (t - c["t"]) / 0.35, max(0.0, (nxt - t) / 0.3)))
    return cur


pip_cache = {}


def pip_at(t):
    cur = None
    for e in pips:
        if e["t"] <= t:
            cur = e if e["kind"] == "pip" else None
    return cur


def frame_at(t):
    i = max(0, bisect.bisect_right(ft, t) - 1)
    return frames[i]


# ------------------------------------------------------------------ drawing
def mouse_arrow(d, x, y, s=1.0):
    p = [(0, 0), (0, 26), (6, 20), (11, 31), (16, 29), (11, 18), (19, 18)]
    pts = [(x + px * s, y + py * s) for px, py in p]
    d.polygon(pts, fill=(0, 0, 0), outline=(255, 255, 255))
    d.line(pts + [pts[0]], fill=(255, 255, 255), width=max(1, int(2 * s)))


def rounded(img, r):
    m = Image.new("L", img.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, img.width - 1, img.height - 1), r, fill=255)
    out = img.convert("RGBA")
    out.putalpha(m)
    return out


def card(title, sub, sub2=None):
    im = Image.new("RGB", (VW, VH), BG)
    d = ImageDraw.Draw(im)
    # Claude's cursor mark
    p = [(0, 0), (0, 26), (6, 20), (11, 31), (16, 29), (11, 18), (19, 18)]
    s, ox, oy = 4.2, VW / 2 - 40, VH / 2 - 250
    d.polygon([(ox + x * s, oy + y * s) for x, y in p], fill=ORANGE)
    d.text((VW / 2, VH / 2 + 10), title, font=F_TITLE, fill=(245, 244, 238), anchor="mm")
    d.text((VW / 2, VH / 2 + 110), sub, font=F_SUB, fill=(190, 188, 180), anchor="mm")
    if sub2:
        d.text((VW / 2, VH / 2 + 175), sub2, font=F_SUB, fill=ORANGE, anchor="mm")
    return im


INTRO_IMG = card("GhostDesk", "Claude работает в программах на Mac — в фоне, не мешая тебе")
OUTRO_IMG = card("GhostDesk", "Windows и macOS · расширение для Claude", "github.com/Dexilyz/ghostdesk")


_img_cache = {}


def load(name):
    if name not in _img_cache:
        if len(_img_cache) > 8:
            _img_cache.pop(next(iter(_img_cache)))
        _img_cache[name] = Image.open(os.path.join(SRC, "frames", name)).convert("RGB")
    return _img_cache[name]


def footage(t):
    i = max(0, bisect.bisect_right(ft, t) - 1)
    f = frames[i]
    img = load(f["f"])
    if i + 1 < len(frames) and frames[i + 1]["t"] > f["t"]:
        k = (t - f["t"]) / (frames[i + 1]["t"] - f["t"])
        if 0.15 < k < 0.85:
            img = Image.blend(img, load(frames[i + 1]["f"]), k)
    img = img.copy()
    d = ImageDraw.Draw(img)
    mouse_arrow(d, f["mx"] * SCALE, f["my"] * SCALE, SCALE)
    cx, cy, z = camera(t)
    cw, ch = img.width / z, img.width / z * VH / VW
    if ch > img.height / z:
        ch = img.height / z
        cw = ch * VW / VH
    x0 = min(max(0, cx - cw / 2), img.width - cw)
    y0 = min(max(0, cy - ch / 2), img.height - ch)
    view = img.resize((VW, VH), Image.LANCZOS, box=(x0, y0, x0 + cw, y0 + ch))
    view = view.convert("RGBA")

    pe = pip_at(t)
    if pe:
        if pe["path"] not in pip_cache:
            p = Image.open(pe["path"]).convert("RGB")
            w = 560
            p = p.resize((w, int(p.height * w / p.width)), Image.LANCZOS)
            pip_cache[pe["path"]] = rounded(p, 16)
        p = pip_cache[pe["path"]]
        px, py = VW - p.width - 48, 64
        sh = Image.new("RGBA", (p.width + 60, p.height + 60), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle((30, 34, p.width + 30, p.height + 34), 18, fill=(0, 0, 0, 150))
        view.alpha_composite(sh.filter(ImageFilter.GaussianBlur(14)), (px - 30, py - 30))
        frame = Image.new("RGBA", (p.width + 8, p.height + 8), (0, 0, 0, 0))
        ImageDraw.Draw(frame).rounded_rectangle((0, 0, p.width + 7, p.height + 7), 20, fill=ORANGE + (255,))
        view.alpha_composite(frame, (px - 4, py - 4))
        view.alpha_composite(p, (px, py))
        lbl = pe.get("label", "")
        d2 = ImageDraw.Draw(view)
        tw = d2.textlength(lbl, font=F_LBL)
        d2.rounded_rectangle((px, py + p.height + 14, px + tw + 32, py + p.height + 58), 22, fill=(20, 20, 19, 230))
        d2.text((px + 16, py + p.height + 36), lbl, font=F_LBL, fill=(250, 236, 231), anchor="lm")

    c = caption_at(t)
    if c and c[1] > 0:
        text, a = c
        layer = Image.new("RGBA", (VW, VH), (0, 0, 0, 0))
        d3 = ImageDraw.Draw(layer)
        tw = d3.textlength(text, font=F_CAP)
        x0c, y0c = VW / 2 - tw / 2 - 40, VH - 150
        d3.rounded_rectangle((x0c, y0c, x0c + tw + 80, y0c + 84), 42, fill=(20, 20, 19, int(225 * a)),
                             outline=ORANGE + (int(255 * a),), width=3)
        d3.text((VW / 2, y0c + 42), text, font=F_CAP, fill=(245, 244, 238, int(255 * a)), anchor="mm")
        view.alpha_composite(layer)
    return view.convert("RGB")


# ------------------------------------------------------------------ encode
ff = imageio_ffmpeg.get_ffmpeg_exe()
enc = subprocess.Popen([ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{VW}x{VH}",
                        "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                        "-pix_fmt", "yuv420p", "-movflags", "+faststart", OUT_MP4], stdin=subprocess.PIPE)
body = t_end - t_start
total = INTRO + body + OUTRO
n = int(total * FPS)
for i in range(n):
    tt = i / FPS
    if tt < INTRO - XF:
        img = INTRO_IMG
    elif tt < INTRO:
        img = Image.blend(INTRO_IMG, footage(t_start), smooth((tt - (INTRO - XF)) / XF))
    elif tt < INTRO + body:
        img = footage(t_start + tt - INTRO)
    elif tt < INTRO + body + XF:
        img = Image.blend(footage(t_end), OUTRO_IMG, smooth((tt - INTRO - body) / XF))
    else:
        img = OUTRO_IMG
    enc.stdin.write(img.tobytes())
    if i % 150 == 0:
        print(f"{i}/{n}", flush=True)
enc.stdin.close()
enc.wait()
print("video", OUT_MP4, round(total, 1), "s")
