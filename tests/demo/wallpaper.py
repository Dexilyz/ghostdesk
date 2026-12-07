"""Paints a calm wallpaper for the demo and sets it on every screen (no permission needed)."""
import AppKit
from PIL import Image, ImageDraw, ImageFilter

W, H = 2560, 1600
img = Image.new("RGB", (W, H), (28, 24, 44))
d = ImageDraw.Draw(img)
for (x, y, r, c) in ((500, 380, 700, (83, 74, 183)), (2050, 1150, 800, (153, 60, 29)),
                     (1400, 200, 520, (15, 110, 86)), (300, 1400, 600, (60, 52, 137))):
    d.ellipse((x - r, y - r, x + r, y + r), fill=c)
img = img.filter(ImageFilter.GaussianBlur(260))
path = "/tmp/gd-demo-wallpaper.jpg"
img.save(path, quality=92)
url = AppKit.NSURL.fileURLWithPath_(path)
ws = AppKit.NSWorkspace.sharedWorkspace()
for s in AppKit.NSScreen.screens():
    ok, err = ws.setDesktopImageURL_forScreen_options_error_(url, s, {}, None)
    print("wallpaper", ok, err)
