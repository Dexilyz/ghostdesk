"""Test of the shared-screen mode on the user's REAL desktop, using only WinBG's own test window.

The test window is opened behind all of the user's windows, minimized and then restored behind
again (like a Telegram window in the tray), worked on through the ghost cursor, and closed.
Checks: the user's focus never moves, the test window never comes on top, the ghost cursor sits
exactly one step above the test window, and every action lands."""
import ctypes
import os
import subprocess
import sys
import threading
import time

import win32con
import win32gui

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import winbg  # noqa: E402
from winbg import WinBG  # noqa: E402

DEMO = "--demo" in sys.argv  # demo mode: leave it slow and visible for the user to watch
results = []


def check(name, ok, info=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({info})" if info else ""))


user_fg = win32gui.GetForegroundWindow()
if winbg.user_in_fullscreen() and "--force" not in sys.argv:
    print("You are in a fullscreen app (" + win32gui.GetWindowText(user_fg).strip() + "): not testing now.")
    sys.exit(2)
fg_seen, on_top_seen, stop = set(), [], []


def watch(get_h):
    while not stop:
        fg = win32gui.GetForegroundWindow()
        fg_seen.add(fg)
        h = get_h()
        if h and fg and fg != h and not DEMO:
            # walk down from the user's current window: the test window must be below it
            w, below = fg, False
            while w:
                w = win32gui.GetWindow(w, win32con.GW_HWNDNEXT)
                if w == h:
                    below = True
                    break
            if not below:
                on_top_seen.append(win32gui.GetWindowText(fg)[:30])
        time.sleep(0.05)


box = {"h": None}
threading.Thread(target=watch, args=(lambda: box["h"],), daemon=True).start()


def job():
    b = WinBG()
    # start the test window hidden from view: no activation, then straight to the bottom
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 7  # SW_SHOWMINNOACTIVE: starts minimized, never on top
    subprocess.Popen(r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile '
                     rf'-ExecutionPolicy Bypass -File "{HERE}\testapp.ps1"', startupinfo=si)
    for _ in range(60):
        try:
            box["h"] = h = b.resolve_window("WinBG test app")
            break
        except ValueError:
            time.sleep(0.2)
    check("test window started", bool(box["h"]))
    print(b.unhide_behind(h))
    time.sleep(0.5)
    check("restored without coming forward", win32gui.GetForegroundWindow() == user_fg
          or win32gui.GetForegroundWindow() != h)

    press = b.find(h, name="Press me", type="Button")[0]["ref"]
    t = time.time()
    b.click(press)
    b.click(press)
    check("ghost cursor process running", winbg.ghost_alive())
    gh = win32gui.FindWindow("ClaudeGhostCursor", None)
    time.sleep(0.2)
    check("ghost cursor stacked right above the test window",
          gh and win32gui.GetWindow(gh, win32con.GW_HWNDNEXT) == h,
          f"ghost={gh} next={win32gui.GetWindow(gh, win32con.GW_HWNDNEXT) if gh else None} test={h}")
    check("ghost cursor visible flag", gh and win32gui.IsWindowVisible(gh))
    b.set_text(b.find(h, type="Edit")[0]["ref"], "Это Claude печатает в твоём окне")
    b.click(b.find(h, name="Option")[0]["ref"])
    title = win32gui.GetWindowText(h)
    check("actions landed in the background window",
          "[2 clicks]" in title and "Claude печатает" in title and "check=True" in title, title)
    check("paced so it can be watched", time.time() - t > 2.0, f"{time.time() - t:.1f}s")

    # typed through window messages, like into a chat input
    r = b.find(h, type="Edit")[0]["rect"]
    l, tp, _, _ = win32gui.GetWindowRect(h)
    b.set_text(b.find(h, type="Edit")[0]["ref"], "")
    b.post_click(h, r[0] - l + 15, r[1] - tp + r[3] // 2)
    b.post_text(h, "печатаю как с клавиатуры")
    time.sleep(0.3)
    check("post_text into background window", "печатаю как с клавиатуры" in win32gui.GetWindowText(h),
          win32gui.GetWindowText(h))
    if DEMO:
        time.sleep(4)
    b.window_action(h, "close")
    time.sleep(0.5)


t = threading.Thread(target=job)
t.start()
t.join()
stop.append(1)
gh = win32gui.FindWindow("ClaudeGhostCursor", None)
check("my windows never took your focus", box["h"] not in fg_seen and gh not in fg_seen,
      ", ".join(sorted({win32gui.GetWindowText(x)[:25] for x in fg_seen if x})))
if not DEMO:
    check("test window never came above your window", not on_top_seen, str(on_top_seen[:3]))
print(f"{sum(results)}/{len(results)} passed")
