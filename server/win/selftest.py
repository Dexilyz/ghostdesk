"""WinBG self-test: runs entirely on the hidden desktop with its own test window,
so it never touches the user's apps, mouse, keyboard or focus."""
import os
import sys
import threading
import time

import win32gui

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from winbg import WinBG, HIDDEN_DESKTOP  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else None
results = []


def check(name, ok, info=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({info})" if info else ""))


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
    check("window starts on hidden desktop", h is not None)
    title = lambda: win32gui.GetWindowText(h)  # noqa: E731
    try:
        print(b.tree(h, depth=4, only_interactive=True))
        press = b.find(h, name="Press me", type="Button")[0]["ref"]
        for _ in range(3):
            b.click(press)
        time.sleep(0.3)
        check("UIA invoke button x3", "[3 clicks]" in title(), title())

        edit = b.find(h, type="Edit")[0]["ref"]
        b.set_text(edit, "set by UIA")
        time.sleep(0.2)
        check("UIA set text", "[set by UIA]" in title(), title())
        check("UIA read text", b.read_text(edit) == "set by UIA")

        b.click(b.find(h, name="Option")[0]["ref"])
        time.sleep(0.2)
        check("UIA toggle checkbox", "check=True" in title(), title())

        png, scale, size = b.snapshot(h)
        if OUT:
            open(OUT, "wb").write(png)
        check("snapshot of hidden window", len(png) > 2000, f"{len(png)} bytes {size}")

        b.set_text(edit, "")
        l, t, _, _ = win32gui.GetWindowRect(h)
        r = b.find(h, type="Edit")[0]["rect"]
        b.post_click(h, r[0] - l + 10, r[1] - t + r[3] // 2)
        time.sleep(0.2)
        b.post_text(h, "posted chars")
        time.sleep(0.3)
        check("post_click + post_text", "[posted chars]" in title(), title())

        r = b.find(h, name="Press me", type="Button")[0]["rect"]
        b.post_click(h, r[0] - l + r[2] // 2, r[1] - t + r[3] // 2)
        time.sleep(0.3)
        print("INFO post_click on a WinForms button:", "works" if "[4 clicks]" in title() else "ignored (use ui_click for real buttons)")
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
check("test window never had focus on the user's screen", not any("WinBG test" in x for x in fg_titles))
print(f"{sum(results)}/{len(results)} passed")

