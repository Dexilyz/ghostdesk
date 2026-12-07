"""Screen recorder for the demo: grabs the whole screen ~20 times a second into OUT/frames,
with the time and the real mouse position of every frame in OUT/frames.jsonl.
Stops when OUT/stop exists."""
import json
import os
import sys
import time

import Quartz
from PIL import Image

OUT = sys.argv[1]
FR = os.path.join(OUT, "frames")
os.makedirs(FR, exist_ok=True)
FPS = 20


def grab():
    ref = Quartz.CGWindowListCreateImage(Quartz.CGRectInfinite, Quartz.kCGWindowListOptionOnScreenOnly,
                                         Quartz.kCGNullWindowID, Quartz.kCGWindowImageDefault)
    w, h = Quartz.CGImageGetWidth(ref), Quartz.CGImageGetHeight(ref)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(ref))
    return Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", Quartz.CGImageGetBytesPerRow(ref), 1)


log = open(os.path.join(OUT, "frames.jsonl"), "w")
n = 0
while not os.path.exists(os.path.join(OUT, "stop")):
    t0 = time.time()
    img = grab()
    m = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    name = f"{n:06d}.jpg"
    img.convert("RGB").save(os.path.join(FR, name), quality=90)
    log.write(json.dumps({"t": t0, "f": name, "mx": m.x, "my": m.y, "w": img.width, "h": img.height}) + "\n")
    log.flush()
    n += 1
    time.sleep(max(0.0, 1 / FPS - (time.time() - t0)))
print(n, "frames")
