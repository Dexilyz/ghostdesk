"""Replay self-test, entirely on the hidden desktop: records real steps in the test window, then
plays the replay there too. Never touches the user's screen. Saves sample replay pictures to the
folder given as the first argument."""
import os
import sys
import tempfile
import threading
import time

import win32gui

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import replay  # noqa: E402
from winbg import WinBG, HIDDEN_DESKTOP, _grab  # noqa: E402
import ghost  # noqa: E402,F401  (structures the player borrows)

OUT = sys.argv[1] if len(sys.argv) > 1 else tempfile.gettempdir()
replay.REPLAY_DIR = os.path.join(tempfile.gettempdir(), "winbg-replaytest")
replay.LOG = os.path.join(replay.REPLAY_DIR, "steps.jsonl")
results = []


def check(name, ok, info=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({info})" if info else ""))


class FakeGhost:
    pos = None
    anim = None
    press_t = 0.0
    target = None
    last_event = 0.0


def job():
    b = WinBG(HIDDEN_DESKTOP)
    b.launch(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
             f'-NoProfile -ExecutionPolicy Bypass -File "{os.path.join(HERE, "testapp.ps1")}"')
    h = None
    for _ in range(40):
        try:
            h = b.resolve_window("WinBG test app")
            break
        except ValueError:
            time.sleep(0.3)
    check("test window on hidden desktop", h is not None)
    rec = replay.Recorder(lambda hw, w, hh: b._desk_pool.submit(_grab, hw, w, hh).result())
    try:
        press = b.find(h, name="Press me", type="Button")[0]
        edit = b.find(h, type="Edit")[0]
        cx = lambda e: e["rect"][0] + e["rect"][2] // 2  # noqa: E731
        cy = lambda e: e["rect"][1] + e["rect"][3] // 2  # noqa: E731
        rec.record(h, "move", cx(edit), cy(edit), "Веду курсор к полю")
        for i in range(2):
            rec.record(h, "click", cx(press), cy(press), "Нажимаю «Press me»", delay=0.3)
            b.click(press["ref"])
            time.sleep(0.5)
        rec.record(h, "click", cx(edit), cy(edit), "Нажимаю на поле", delay=0.2)
        b.set_text(edit["ref"], "привет из повтора")
        rec.record(h, "typed", cx(edit), cy(edit), "привет из повтора", delay=0.2)
        time.sleep(0.6)
        rec.record(h, "keys", None, None, "ctrl+s", delay=0.1)
        rec._pool.shutdown(wait=True)
        steps = replay.load_steps()
        check("steps recorded with pictures", len(steps) == 6 and all(
            os.path.exists(os.path.join(replay.REPLAY_DIR, s["frame"])) for s in steps), f"{len(steps)} steps")
        check("click positions relative to window", all(0 <= s.get("x", 0) <= s["rect"][2] for s in steps))

        # playback on a thread that lives on the hidden desktop
        out = {}

        def play():
            b.hdesk.SetThreadDesktop()
            g = FakeGhost()
            l, t, r, bb = win32gui.GetWindowRect(h)
            p = replay.Player(g, steps, [l, t, r - l, bb - t])
            shots, t0, n = [], time.time(), 0
            import ctypes
            msg = ctypes.wintypes.MSG()
            while p.tick():
                while ctypes.windll.user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    ctypes.windll.user32.DispatchMessageW(ctypes.byref(msg))
                n += 1
                if p.caption and p.caption not in [c for c, _ in shots]:
                    shots.append((p.caption, p.compose()))
                if g.anim:
                    (x0, y0), (x1, y1), a0, d = g.anim
                    k = min(1, (time.time() - a0) / d)
                    g.pos = (x0 + (x1 - x0) * k, y0 + (y1 - y0) * k)
                time.sleep(1 / 60)
                if time.time() - t0 > 40:
                    break
            out.update(dur=time.time() - t0, ticks=n, shots=shots, pos=g.pos, target=g.target == p.hwnd)
            p.close()
        th = threading.Thread(target=play)
        th.start()
        th.join()
        check("replay plays to the end", 5 < out["dur"] < 30, f"{out['dur']:.1f} s, {out['ticks']} ticks")
        check("cursor follows recorded clicks", out["pos"] is not None and out["target"])
        caps = [c for c, _ in out["shots"]]
        check("captions shown", any("Press me" in c for c in caps) and any("Пишу: привет" in c for c in caps)
              and "Конец повтора" in caps, " | ".join(caps)[:200])
        for i, (c, img) in enumerate(out["shots"]):
            if any(k in c for k in ("Press me", "привет из повтора", "Конец")):
                img.save(os.path.join(OUT, f"replay_{i}.png"))
    finally:
        if h:
            b.window_action(h, "close")


fg_titles = set()
stop = []


def watch():
    while not stop:
        fg_titles.add(win32gui.GetWindowText(win32gui.GetForegroundWindow()))
        time.sleep(0.1)


w = threading.Thread(target=watch)
w.start()
t = threading.Thread(target=job)
t.start()
t.join()
stop.append(1)
w.join()
check("nothing took focus on the user's screen",
      not any(("WinBG test" in x or "Повтор" in x) for x in fg_titles), ", ".join(sorted(fg_titles))[:120])
print(f"{sum(results)}/{len(results)} passed")
