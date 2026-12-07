"""The scenario filmed for the GhostDesk video (macOS), with two cameras:
  - the whole screen, as the user sees it (record_mac.py, separate process),
  - Claude's own view: a live picture of the window Claude is working in, even when that window
    is hidden or covered (thread below, OUT/claude + OUT/claude.jsonl).
The "user" watches a stream in Chrome while Claude works:
  1. in its own TextEdit copy, launched hidden (nothing appears on the user's screen),
  2. in the user's notes window that sits behind Chrome (orange caret, letter by letter),
  3. the user switches to the notes and watches, then goes back to the stream.
OUT/events.jsonl: captions, camera focus, Claude-view labels and carets, each with a time."""
import faulthandler
import json
import os
import subprocess
import sys
import threading
import time

faulthandler.dump_traceback_later(200, exit=True)  # if it hangs, show where

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "server", "mac"))
import AppKit  # noqa: E402
import ApplicationServices as AX  # noqa: E402
import Quartz  # noqa: E402
from PIL import Image  # noqa: E402
import macbg  # noqa: E402

OUT = sys.argv[1]
HERE = os.path.dirname(os.path.abspath(__file__))
log = open(os.path.join(OUT, "events.jsonl"), "w")
fr = AppKit.NSScreen.mainScreen().frame()
W, H = fr.size.width, fr.size.height
lock = threading.Lock()


def ev(kind, **kw):
    kw.update(kind=kind, t=time.time())
    if kind != "claude_caret":
        print("EV", kind, kw.get("text", kw.get("label", "")), flush=True)
    with lock:
        log.write(json.dumps(kw, ensure_ascii=False) + "\n")
        log.flush()


def caption(text, focus=None, zoom=1.0):
    ev("caption", text=text, focus=focus or [W / 2, H / 2], zoom=zoom)


def ax_window(pid, title_part):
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


def glide_mouse(x, y, dur=0.8):
    m = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    n = max(1, int(dur * 60))
    for i in range(1, n + 1):
        k = i / n
        k = k * k * (3 - 2 * k)
        Quartz.CGWarpMouseCursorPosition(Quartz.CGPoint(m.x + (x - m.x) * k, m.y + (y - m.y) * k))
        time.sleep(dur / n)


def user_click_at(x, y, dur=0.8):
    """The person at the computer: glides their real mouse to (x, y) and clicks there."""
    glide_mouse(x, y, dur)
    ev("user_click", x=x, y=y)
    for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        e = Quartz.CGEventCreateMouseEvent(None, kind, Quartz.CGPoint(x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, e)
        time.sleep(0.06)


def activate(pid):
    AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid).activateWithOptions_(
        AppKit.NSApplicationActivateIgnoringOtherApps)


_vf = AppKit.NSScreen.mainScreen().visibleFrame()
FILL = [int(_vf.origin.x), int(H - _vf.origin.y - _vf.size.height), int(_vf.size.width), int(_vf.size.height)]


def fs_button(full=False):
    x, y, w, h = FILL if full else (cx, cy, cw, ch)
    return x + w - 50, y + h - 43


def stream_fill(full):
    """The player's full-screen button: the stream fills the whole screen (same desktop, menu bar and Dock stay)."""
    place(stream_ax, *(FILL if full else (cx, cy, cw, ch)))


# ------------------------------------------------------------------ Claude's camera
view = {"wid": None, "stop": False}
os.makedirs(os.path.join(OUT, "claude"), exist_ok=True)
clog = open(os.path.join(OUT, "claude.jsonl"), "w")


def window_rect(wid):
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, wid) or []:
        b = w.get("kCGWindowBounds") or {}
        return [b.get("X", 0), b.get("Y", 0), b.get("Width", 0), b.get("Height", 0)]
    return None


_counter = {"n": 0}
_busy = threading.Semaphore(4)


def _save(img, wid, rect, t0):
    with lock:
        n = _counter["n"]
        _counter["n"] += 1
    name = f"{n:05d}.jpg"
    img.convert("RGB").save(os.path.join(OUT, "claude", name), quality=90)
    with lock:
        clog.write(json.dumps({"t": t0, "f": name, "wid": wid, "rect": rect, "w": img.width, "h": img.height}) + "\n")
        clog.flush()


def _shot_hidden(wid, rect, t0, k):
    """A hidden app's window: the window server still draws it for screencapture -l (slow, so
    several run at once to keep the picture moving)."""
    try:
        p = f"/tmp/gd-demo/cam{k % 8}.png"
        subprocess.run(["screencapture", "-x", "-o", f"-l{int(wid)}", p], capture_output=True, timeout=5)
        img = Image.open(p)
        img.load()
        # screencapture takes the picture at the end of its ~0.3 s run, not when it was asked:
        # stamp the frame with that moment, or the text runs ahead of the caret drawn over it
        _save(img, wid, rect, time.time() - 0.04)
    except Exception as e:  # noqa: BLE001
        print("claude camera (hidden):", repr(e), flush=True)
    finally:
        _busy.release()


def claude_camera():
    k = 0
    while not view["stop"]:
        t0 = time.time()
        wid = view["wid"]
        if wid:
            try:
                rect = window_rect(wid) or view.get("rect")
                ref = None if view.get("hidden") else Quartz.CGWindowListCreateImage(
                    Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, wid,
                    Quartz.kCGWindowImageBoundsIgnoreFraming)
                if ref is not None and Quartz.CGImageGetWidth(ref) > 1 and rect:
                    w, h = Quartz.CGImageGetWidth(ref), Quartz.CGImageGetHeight(ref)
                    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(ref))
                    _save(Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA",
                                           Quartz.CGImageGetBytesPerRow(ref), 1), wid, rect, t0)
                elif rect and _busy.acquire(blocking=False):
                    k += 1
                    threading.Thread(target=_shot_hidden, args=(wid, rect, t0, k), daemon=True).start()
            except Exception as e:  # noqa: BLE001
                print("claude camera:", repr(e), flush=True)
        time.sleep(max(0.0, 1 / 24 - (time.time() - t0)))

# ------------------------------------------------------------------ the user's own setup
os.makedirs("/tmp/gd-demo", exist_ok=True)
notes = "/tmp/gd-demo/Заметки.txt"
with open(notes, "w") as f:
    f.write("Список на выходные\n\n- купить молоко\n")
subprocess.run(["open", "-a", "TextEdit", notes], check=True)
time.sleep(3)
te_pid = pid_of("TextEdit")
notes_win = ax_window(te_pid, "Заметки")
nx, ny, nw, nh = 60, 110, int(W * 0.46), int(H * 0.62)
place(notes_win, nx, ny, nw, nh)

cx, cy, cw, ch = int(W * 0.30), 70, int(W * 0.66), int(H * 0.80)
os.makedirs("/tmp/gd-demo/chrome/Default", exist_ok=True)
with open("/tmp/gd-demo/chrome/Default/Preferences", "w") as f:
    json.dump({"translate": {"enabled": False}, "translate_blocked_languages": ["ru", "en"],
               "browser": {"has_seen_welcome_page": True}}, f)
subprocess.run(["open", "-na", "Google Chrome", "--args", "--no-first-run", "--no-default-browser-check",
                "--user-data-dir=/tmp/gd-demo/chrome", "--disable-features=Translate,TranslateUI",
                "--disable-translate", "--lang=ru", f"--app=file://{HERE}/page.html#fill",
                f"--window-position={cx},{cy}", f"--window-size={cw},{ch}"], check=True)
time.sleep(6)
chrome_pid = pid_of("Google Chrome")
stream_ax = ax_window(chrome_pid, "Lo-fi")
place(stream_ax, cx, cy, cw, ch)

# the user's Claude chat, at the left, where they will type the task
kx, ky, kw, kh = 40, int(H * 0.34), int(W * 0.24), int(H * 0.52)
before = set(subprocess.run(["pgrep", "-x", "Google Chrome"], capture_output=True, text=True).stdout.split())
os.makedirs("/tmp/gd-demo/chat/Default", exist_ok=True)
with open("/tmp/gd-demo/chat/Default/Preferences", "w") as f:
    json.dump({"translate": {"enabled": False}, "browser": {"has_seen_welcome_page": True}}, f)
subprocess.run(["open", "-na", "Google Chrome", "--args", "--no-first-run", "--no-default-browser-check",
                "--user-data-dir=/tmp/gd-demo/chat", "--disable-features=Translate,TranslateUI", "--lang=ru",
                f"--app=file://{HERE}/chat.html", f"--window-position={kx},{ky}", f"--window-size={kw},{kh}"],
               check=True)
time.sleep(5)
new = [p for p in subprocess.run(["pgrep", "-x", "Google Chrome"], capture_output=True, text=True).stdout.split()
       if p not in before]
chat_pid = int(new[-1]) if new else chrome_pid
print("chat pid", chat_pid, "stream pid", chrome_pid, flush=True)
try:
    place(ax_window(chat_pid, "Claude"), kx, ky, kw, kh)
except Exception as e:  # noqa: BLE001
    print("chat place:", e, flush=True)
activate(chrome_pid)
time.sleep(1.5)
Quartz.CGWarpMouseCursorPosition(Quartz.CGPoint(cx + cw * 0.55, cy + ch * 0.45))  # the user's mouse rests on the player

user = macbg.MacBG(None)
hidden = macbg.MacBG(macbg.HIDDEN_DESKTOP)
print(macbg.start_ghost(wait=8))
ghost_offset = os.path.getsize(macbg.EV_FILE) if os.path.exists(macbg.EV_FILE) else 0
threading.Thread(target=claude_camera, daemon=True).start()
time.sleep(1)

# ------------------------------------------------------------------ 1. the user watches a stream
ev("start")
caption("Ты смотришь эфир.")
time.sleep(3.0)

# ------------------------------------------------------------------ 1b. the user gives Claude the task in the chat
chat_c = [kx + kw * 0.5, ky + kh * 0.55]
caption("Ты пишешь Claude задачу.", focus=chat_c, zoom=1.9)
user_click_at(kx + kw * 0.5, ky + kh - 40)     # the person clicks into the message box and types
activate(chat_pid)
time.sleep(5.9)
ev("task")
caption("Claude отвечает — и уходит работать в фон.", focus=chat_c, zoom=1.9)
time.sleep(2.9)
caption("А ты — обратно к эфиру.")
user_click_at(cx + cw * 0.5, cy + 12)  # back to the stream
activate(chrome_pid)
time.sleep(0.5)
caption("И разворачиваешь эфир на весь экран.")
user_click_at(*fs_button())
stream_fill(True)
time.sleep(0.8)
glide_mouse(W * 0.55, H * 0.45, 0.7)
time.sleep(1.2)

# ------------------------------------------------------------------ 2. Claude's own hidden program
caption("Claude открывает TextEdit. Только для себя.")
report = "/tmp/gd-demo/Отчёт.txt"
open(report, "w").close()
print(hidden.launch(report))
time.sleep(1.5)
hw = [w for w in hidden.list_windows() if "Отч" in w["title"]] or hidden.list_windows()
hwid = hw[0]["hwnd"]
print("hidden copy on screen:", [w["title"] for w in hidden._windows()
                                 if w["pid"] in hidden.my_pids and w["on_screen"]], flush=True)
view["rect"] = hidden._win_info(hwid)["rect"]
view["hidden"] = True
view["wid"] = hwid
ev("claude_win", wid=hwid, label="TextEdit · скрыт от тебя")
area = hidden.find(hwid, type="AXTextArea")[0]
el = hidden.element(area["ref"])
text = "Отчёт за неделю\n\nПродажи: 1 240 шт. (+12%)\nНовые клиенты: 38\nВозвраты: 2\nИтог: неделя лучше прошлой\n"
time.sleep(0.6)
for k in range(0, len(text) + 1):
    AX.AXUIElementSetAttributeValue(el, "AXValue", text[:k])
    b = hidden._caret_box(el, k)
    if b:
        ev("claude_caret", wid=hwid, x=b[0], y=b[1], h=b[2])
    if k == 40:
        caption("На твоём экране — ничего нового.")
    time.sleep(0.085)
time.sleep(2.0)

# ------------------------------------------------------------------ 3. Claude in the user's window behind Chrome
uw = [w for w in user.list_windows("Заметки") if w["pid"] == te_pid][0]["hwnd"]
view["rect"] = None
view["hidden"] = False
view["wid"] = uw
ev("claude_win", wid=uw, label="Твои заметки · за окном Chrome")
caption("Он дописывает твои заметки. Они за окном Chrome.")
time.sleep(1.4)
ua = user.find(uw, type="AXTextArea")[0]
user.set_text(ua["ref"], "- забрать посылку\n- позвонить бабушке\n", append=True)
caption("Оранжевая каретка — это пишет Claude. Твоя мышь на месте.",
        focus=[W * 0.55, H * 0.45], zoom=1.35)
time.sleep(3.2)

# ------------------------------------------------------------------ 4. the user switches to the notes
caption("Свернёшь эфир — и переключишься на заметки.")
user_click_at(*fs_button(full=True))
stream_fill(False)
time.sleep(1.6)
user_click_at(nx + nw * 0.5, ny + 12)          # the person clicks the notes' title bar
activate(te_pid)
caption("Видно, как он пишет.", focus=[nx + nw * 0.24, ny + nh * 0.22], zoom=2.3)
time.sleep(1.4)
user.set_text(ua["ref"], "- записаться к стоматологу\n", append=True)
time.sleep(2.6)

# ------------------------------------------------------------------ 5. back to the stream
caption("Вернулся к эфиру. Claude продолжает.")
user_click_at(cx + cw * 0.5, cy + 12)          # and back to the stream
activate(chrome_pid)
time.sleep(0.4)
user_click_at(*fs_button())                     # and full screen again
stream_fill(True)
time.sleep(0.8)
glide_mouse(W * 0.55, H * 0.45, 0.6)
time.sleep(1.2)
user.set_text(ua["ref"], "Готово: 4 дела в списке\n", append=True)
time.sleep(2.6)
caption("Claude — в фоне. Ты — на переднем плане.")
time.sleep(3.6)
ev("end")
view["stop"] = True
time.sleep(0.3)

# the ghost's own event log (arrow moves, clicks, carets) for Claude's panel
with open(macbg.EV_FILE, "rb") as f:
    f.seek(ghost_offset)
    open(os.path.join(OUT, "ghost_events.jsonl"), "wb").write(f.read())
