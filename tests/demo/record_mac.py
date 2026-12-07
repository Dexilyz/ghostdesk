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
FPS = 30


def grab():
    # (CGDisplayCreateImage measured slower on the GitHub Mac: 10 fps against 17)
    ref = Quartz.CGWindowListCreateImage(Quartz.CGRectInfinite, Quartz.kCGWindowListOptionOnScreenOnly,
                                         Quartz.kCGNullWindowID, Quartz.kCGWindowImageNominalResolution)
    w, h = Quartz.CGImageGetWidth(ref), Quartz.CGImageGetHeight(ref)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(ref))
    return Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", Quartz.CGImageGetBytesPerRow(ref), 1)


from concurrent.futures import ThreadPoolExecutor
pool = ThreadPoolExecutor(4)
log = open(os.path.join(OUT, "frames.jsonl"), "w")
n = 0
t_first = time.time()
while not os.path.exists(os.path.join(OUT, "stop")):
    t0 = time.time()
    img = grab()
    m = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    name = f"{n:06d}.jpg"
    pool.submit(lambda im, p: im.convert("RGB").save(p, quality=90), img, os.path.join(FR, name))
    log.write(json.dumps({"t": t0, "f": name, "mx": m.x, "my": m.y, "w": img.width, "h": img.height}) + "\n")
    log.flush()
    n += 1
    time.sleep(max(0.0, 1 / FPS - (time.time() - t0)))
pool.shutdown(wait=True)
print(n, "frames,", round(n / max(0.1, time.time() - t_first), 1), "fps")
