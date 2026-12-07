"""Gets the GitHub Windows machine ready to film: 1920x1080, a calm wallpaper, no Chrome nags."""
import ctypes

import pywintypes  # noqa: F401
import win32api
import win32con
from PIL import Image, ImageDraw, ImageFilter

try:
    dm = win32api.EnumDisplaySettings(None, win32con.ENUM_CURRENT_SETTINGS)
    print("screen before:", dm.PelsWidth, dm.PelsHeight)
    dm.PelsWidth, dm.PelsHeight = 1920, 1080
    dm.Fields = win32con.DM_PELSWIDTH | win32con.DM_PELSHEIGHT
    print("change:", win32api.ChangeDisplaySettings(dm, win32con.CDS_UPDATEREGISTRY))
except Exception as e:  # noqa: BLE001
    print("resolution:", e)
print("screen now:", win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1))

W, H = 2560, 1440
img = Image.new("RGB", (W, H), (18, 32, 58))
d = ImageDraw.Draw(img)
for (x, y, r, c) in ((520, 360, 700, (0, 92, 175)), (2050, 1050, 760, (24, 120, 140)),
                     (1400, 180, 520, (70, 60, 160)), (300, 1300, 600, (10, 60, 120))):
    d.ellipse((x - r, y - r, x + r, y + r), fill=c)
img = img.filter(ImageFilter.GaussianBlur(240))
path = r"C:\gd-demo-wallpaper.jpg"
img.save(path, quality=92)
print("wallpaper:", ctypes.windll.user32.SystemParametersInfoW(20, 0, path, 3))

# the runner's own console windows stay out of the picture
import win32gui  # noqa: E402


def _hide(h, _):
    if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) in ("CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass"):
        win32gui.ShowWindow(h, 6)   # SW_MINIMIZE
        print("minimized:", win32gui.GetWindowText(h)[:60])


win32gui.EnumWindows(_hide, None)
