"""Live demo: opens the viewer and works the test window on the invisible desktop,
slowly enough to watch. Run: .venv\\Scripts\\python.exe demo.py"""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from winbg import WinBG, HIDDEN_DESKTOP  # noqa: E402


def job():
    b = WinBG(HIDDEN_DESKTOP)
    b.launch(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
             f'-NoProfile -ExecutionPolicy Bypass -File "{os.path.join(HERE, "testapp.ps1")}"')
    b.wait_for("WinBG test app", "Press me", timeout=15)
    time.sleep(1)
    h = b.resolve_window("WinBG test app")
    press = b.find(h, name="Press me", type="Button")[0]["ref"]
    for _ in range(3):
        b.click(press)
    b.set_text(b.find(h, type="Edit")[0]["ref"], "Привет! Это Claude печатает сам")
    b.click(b.find(h, name="Option")[0]["ref"])
    time.sleep(1.5)
    b._say("Готово, закрываю окно")
    time.sleep(1.5)
    b.window_action(h, "close")
    b._say("Готово")


t = threading.Thread(target=job)
t.start()
t.join()
