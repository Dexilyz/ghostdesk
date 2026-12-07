"""The scenario filmed for the GhostDesk video (macOS).
The "user" watches a stream in Chrome while Claude works:
  1. in its own TextEdit copy, launched hidden (nothing appears on screen),
  2. in the user's notes window that sits behind Chrome (orange ghost cursor, letter-by-letter typing),
  3. the user switches to the notes and sees Claude's cursor at work, then goes back to the stream.
Writes OUT/events.jsonl: captions, camera focus and pictures of the hidden window, each with a time."""
import json
import os
import subprocess
import sys
import time
import faulthandler
faulthandler.dump_traceback_later(150, exit=True)  # if it hangs, show where

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "server", "mac"))
import AppKit  # noqa: E402
import ApplicationServices as AX  # noqa: E402
import Quartz  # noqa: E402
import macbg  # noqa: E402

OUT = sys.argv[1]
HERE = os.path.dirname(os.path.abspath(__file__))
log = open(os.path.join(OUT, "events.jsonl"), "w")
fr = AppKit.NSScreen.mainScreen().frame()
W, H = fr.size.width, fr.size.height


def ev(kind, **kw):
    print("EV", kind, kw.get("text", ""), flush=True)
    kw.update(kind=kind, t=time.time())
    log.write(json.dumps(kw, ensure_ascii=False) + "\n")
    log.flush()


def caption(text, focus=None, zoom=1.0):
    ev("caption", text=text, focus=focus or [W / 2, H / 2], zoom=zoom)


def ax_window(pid, title_part):
    print("waiting for window", title_part, "pid", pid, flush=True)
    app = AX.AXUIElementCreateApplication(pid)
    for _ in range(40):
        for w in macbg._ax(app, "AXWindows") or []:
            if title_part in (macbg._ax(w, "AXTitle") or ""):
                return w
        time.sleep(0.25)
    raise RuntimeError(f"no window {title_part!r} in pid {pid}")


def place(el, x, y, w, h):
    AX.AXUIElementSetAttributeValue(el, "AXPosition", AX.AXValueCreate(AX.kAXValueCGPointType, Quartz.CGPoint(x, y)))
    AX.AXUIElementSetAttributeValue(el, "AXSize", AX.AXValueCreate(AX.kAXValueCGSizeType, Quartz.CGSize(w, h)))


def pid_of(name):
    out = subprocess.run(["pgrep", "-x", name], capture_output=True, text=True).stdout.split()
    return int(out[-1]) if out else None


def activate(pid):
    AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid).activateWithOptions_(
        AppKit.NSApplicationActivateIgnoringOtherApps)


# ------------------------------------------------------------------ the user's own setup
os.makedirs("/tmp/gd-demo", exist_ok=True)
notes = "/tmp/gd-demo/Заметки.txt"
with open(notes, "w") as f:
    f.write("Список на выходные\n\n- купить молоко\n")
subprocess.run(["open", "-a", "TextEdit", notes], check=True)
time.sleep(3)
te_pid = pid_of("TextEdit")
print("TextEdit pid", te_pid, flush=True)
notes_win = ax_window(te_pid, "Заметки")
nx, ny, nw, nh = 60, 110, int(W * 0.46), int(H * 0.62)
place(notes_win, nx, ny, nw, nh)

cx, cy, cw, ch = int(W * 0.30), 70, int(W * 0.66), int(H * 0.80)
os.makedirs("/tmp/gd-demo/chrome/Default", exist_ok=True)
with open("/tmp/gd-demo/chrome/Default/Preferences", "w") as f:
    json.dump({"translate": {"enabled": False}, "translate_blocked_languages": ["ru", "en"],
               "browser": {"has_seen_welcome_page": True}}, f)
subprocess.run(["open", "-na", "Google Chrome", "--args", "--no-first-run", "--no-default-browser-check",
                "--user-data-dir=/tmp/gd-demo/chrome", "--disable-features=Translate,TranslateUI", "--disable-translate", "--lang=ru", f"--app=file://{HERE}/page.html",
                f"--window-position={cx},{cy}", f"--window-size={cw},{ch}"], check=True)
time.sleep(6)
chrome_pid = pid_of("Google Chrome")
print("Chrome pid", chrome_pid, flush=True)
activate(chrome_pid)
time.sleep(1.5)

Quartz.CGWarpMouseCursorPosition(Quartz.CGPoint(cx + cw * 0.55, cy + ch * 0.45))  # the user's mouse rests on the player
user = macbg.MacBG(None)
hidden = macbg.MacBG(macbg.HIDDEN_DESKTOP)
print(macbg.start_ghost(wait=8))
time.sleep(1)

# ------------------------------------------------------------------ 1. the user watches a stream
ev("start")
caption("Ты смотришь эфир. Мышь, клавиатура и экран — твои")
time.sleep(4.5)

# ------------------------------------------------------------------ 2. Claude's own hidden program
caption("Claude запускает свою копию TextEdit — скрыто. На экране ничего не появилось")
report = "/tmp/gd-demo/Отчёт.txt"
open(report, "w").close()
print(hidden.launch(report))
time.sleep(2.5)
hw = [w for w in hidden.list_windows() if "Отч" in w["title"]] or hidden.list_windows()
hwid = hw[0]["hwnd"]
print("hidden copy on screen:", [w["title"] for w in hidden._windows() if w["pid"] in hidden.my_pids and w["on_screen"]], flush=True)
area = hidden.find(hwid, type="AXTextArea")[0]
text = "Отчёт за неделю\n\nПродажи: 1 240 шт. (+12%)\nНовые клиенты: 38\nВозвраты: 2\n"
for k in range(0, len(text) + 1, 6):
    hidden.set_text(area["ref"], text[:k])
    png, _, _ = hidden.snapshot(hwid)
    path = os.path.join(OUT, f"hidden_{k:03d}.png")
    open(path, "wb").write(png)
    ev("pip", path=path, label="Окно Claude — видит только он")
    time.sleep(0.35)
png, _, _ = hidden.snapshot(hwid)
open(os.path.join(OUT, "hidden_end.png"), "wb").write(png)
ev("pip", path=os.path.join(OUT, "hidden_end.png"), label="Окно Claude — видит только он")
caption("Claude видит своё окно картинкой и работает в нём, а тебе оно не мешает")
time.sleep(4)
ev("pip_off")

# ------------------------------------------------------------------ 3. Claude in the user's window behind Chrome
caption("Теперь Claude дописывает твои заметки — окно за Chrome. Твоя мышь стоит на месте",
        focus=[nx + nw * 0.35, ny + nh * 0.35], zoom=1.6)
time.sleep(1.2)
uw = [w for w in user.list_windows("Заметки") if w["pid"] == te_pid][0]["hwnd"]
ua = user.find(uw, type="AXTextArea")[0]
user.set_text(ua["ref"], "- забрать посылку\n- позвонить бабушке\n", append=True)
time.sleep(2.5)

# ------------------------------------------------------------------ 4. the user switches to the notes
caption("Ты сам переключился в заметки — видно оранжевый курсор Claude и как он печатает",
        focus=[nx + nw * 0.4, ny + nh * 0.4], zoom=1.45)
activate(te_pid)
time.sleep(1.5)
user.set_text(ua["ref"], "- записаться к стоматологу\n", append=True)
time.sleep(1.0)
time.sleep(2)

# ------------------------------------------------------------------ 5. back to the stream
caption("Вернулся к эфиру — Claude спокойно продолжает за ним")
activate(chrome_pid)
time.sleep(1.2)
user.set_text(ua["ref"], "Готово: 4 дела записаны\n", append=True)
time.sleep(3)
caption("Ни одного чужого окна, ни одного прыжка курсора")
time.sleep(3.5)
ev("end")
