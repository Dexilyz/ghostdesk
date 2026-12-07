"""Which way of taking a picture of Claude's hidden window works on macOS? Prints how much of
each picture is non-black and saves them to $RUNNER_TEMP."""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server", "mac"))
import AppKit  # noqa: E402
import ApplicationServices as AX  # noqa: E402
import Quartz  # noqa: E402
from PIL import Image  # noqa: E402
import macbg  # noqa: E402

OUT = os.environ.get("RUNNER_TEMP", "/tmp")


def lit(img):
    g = img.convert("L").point(lambda v: 255 if v > 12 else 0)
    return round(sum(g.histogram()[255:]) / (g.width * g.height), 3)


def cg(wid, opts=Quartz.kCGWindowImageBoundsIgnoreFraming):
    ref = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, wid, opts)
    if ref is None:
        return None
    w, h = Quartz.CGImageGetWidth(ref), Quartz.CGImageGetHeight(ref)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(ref))
    return Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", Quartz.CGImageGetBytesPerRow(ref), 1)


def sc(wid):
    p = os.path.join(OUT, "probe.png")
    subprocess.run(["screencapture", "-x", "-o", f"-l{wid}", p], capture_output=True)
    return Image.open(p).copy() if os.path.exists(p) else None


def report(tag, wid):
    for name, f in (("screencapture", sc), ("CGWindowListCreateImage", cg)):
        try:
            img = f(wid)
            print(f"{tag:28} {name:24} {img.size if img else None} lit={lit(img) if img else '-'}", flush=True)
            if img:
                img.convert("RGB").save(os.path.join(OUT, f"{tag}_{name}.png"))
        except Exception as e:  # noqa: BLE001
            print(f"{tag:28} {name:24} error {e!r}", flush=True)


b = macbg.MacBG(macbg.HIDDEN_DESKTOP)
print(b.launch("TextEdit"))
time.sleep(3)
wins = b.list_windows()
print(wins)
new = b.find(wins[0]["hwnd"], name="New Document")
if new:
    b.click(new[0]["ref"])
    time.sleep(1.5)
    wins = b.list_windows()
wid = [w for w in wins if w["title"]][0]["hwnd"]
area = b.find(wid, type="AXTextArea")
if area:
    b.set_text(area[0]["ref"], "hello from GhostDesk " * 20)
pid = wins[0]["pid"]
app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)

report("hidden_app", wid)

# variant: not hidden, but moved off every screen
el, _ = b._ax_window(wid)
app.unhide()
time.sleep(0.5)
err = AX.AXUIElementSetAttributeValue(el, "AXPosition", AX.AXValueCreate(AX.kAXValueCGPointType, Quartz.CGPoint(30000, 30000)))
time.sleep(0.8)
print("move offscreen err", err, "now at", macbg._rect(el), "on screen:", b._win_info(wid)["on_screen"])
report("offscreen_visible_app", wid)

# variant: minimized
AX.AXUIElementSetAttributeValue(el, "AXMinimized", True)
time.sleep(1.2)
report("minimized", wid)
app.forceTerminate()
