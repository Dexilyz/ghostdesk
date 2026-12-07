"""The scenario filmed for the GhostDesk video (macOS), with two cameras:
  - the whole screen, as the user sees it (record_mac.py, separate process),
  - Claude's own view: a live picture of the window Claude is working in, even when that window
    is hidden or covered (thread below, OUT/claude + OUT/claude.jsonl).
The "user" watches a stream in Chrome while Claude works:
  1. the person types the task in a chat; Claude then writes a report in its own TextEdit, launched hidden,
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

# ------------------------------------------------------------------ the chat page's little server
import http.server  # noqa: E402
import random  # noqa: E402
import urllib.parse  # noqa: E402

chat = {"msgs": [], "typed": 0, "sent": False, "type_now": ""}


class ChatHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=HERE, **kw)

    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/state":
            body = json.dumps({"msgs": chat["msgs"], "type_now": chat["type_now"]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/typed":
            chat["typed"] = int(urllib.parse.parse_qs(u.query).get("n", ["0"])[0])
            self.send_response(204)
            self.end_headers()
            return
        if u.path == "/sent":
            chat["sent"] = True
            self.send_response(204)
            self.end_headers()
            return
        super().do_GET()


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 8765), ChatHandler)
threading.Thread(target=srv.serve_forever, daemon=True).start()


def claude_says(text, step=False):
    chat["msgs"].append({"text": text, "step": step})


# ------------------------------------------------------------------ a person's keyboard
def key_char(ch):
    for down in (True, False):
        e = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
        Quartz.CGEventKeyboardSetUnicodeString(e, len(ch), ch)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, e)
        time.sleep(0.01)


def key_code(code):
    for down in (True, False):
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(None, code, down))
        time.sleep(0.01)


def human_type(text, typo_at=None):
    """Like a person: uneven speed, short stops after words and commas, one typo fixed."""
    rnd = random.Random(7)
    for i, ch in enumerate(text):
        if typo_at is not None and i == typo_at:
            key_char("ф")
            time.sleep(0.34)
            key_code(51)                          # backspace
            time.sleep(0.2)
        key_char(ch)
        d = min(0.3, max(0.045, rnd.gauss(0.09, 0.033)))
        if ch == " ":
            d += rnd.uniform(0.02, 0.1)
        if ch in ",.:":
            d += rnd.uniform(0.25, 0.45)
        time.sleep(d)


# ------------------------------------------------------------------ the user's own setup
os.makedirs("/tmp/gd-demo", exist_ok=True)
notes = "/tmp/gd-demo/Заметки.txt"
with open(notes, "w") as f:
    f.write("Список на выходные\n\n- купить молоко\n")

# layout: the chat on the left, the stream on the right, the notes behind the stream
kx, ky, kw, kh = 30, int(H * 0.33), int(W * 0.325), int(H * 0.55)
cx, cy, cw, ch = int(W * 0.37), 52, int(W * 0.61), int(H * 0.80)
nx, ny, nw, nh = 30, 38, int(W * 0.5), int(H * 0.6)

subprocess.run(["open", "-a", "TextEdit", notes], check=True)
time.sleep(3)
te_pid = pid_of("TextEdit")
notes_win = ax_window(te_pid, "Заметки")
place(notes_win, nx, ny, nw, nh)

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

before = set(subprocess.run(["pgrep", "-x", "Google Chrome"], capture_output=True, text=True).stdout.split())
os.makedirs("/tmp/gd-demo/chat/Default", exist_ok=True)
with open("/tmp/gd-demo/chat/Default/Preferences", "w") as f:
    json.dump({"translate": {"enabled": False}, "browser": {"has_seen_welcome_page": True}}, f)
subprocess.run(["open", "-na", "Google Chrome", "--args", "--no-first-run", "--no-default-browser-check",
                "--user-data-dir=/tmp/gd-demo/chat", "--disable-features=Translate,TranslateUI", "--lang=ru",
                "--app=http://127.0.0.1:8765/chat.html", f"--window-position={kx},{ky}",
                f"--window-size={kw},{kh}"], check=True)
time.sleep(5)
new = [p for p in subprocess.run(["pgrep", "-x", "Google Chrome"], capture_output=True, text=True).stdout.split()
       if p not in before]
chat_pid = int(new[-1]) if new else chrome_pid
try:
    place(ax_window(chat_pid, "Claude"), kx, ky, kw, kh)
except Exception as e:  # noqa: BLE001
    print("chat place:", e, flush=True)
activate(chrome_pid)
time.sleep(1.5)
Quartz.CGWarpMouseCursorPosition(Quartz.CGPoint(cx + cw * 0.55, cy + ch * 0.45))

user = macbg.MacBG(None)
hidden = macbg.MacBG(macbg.HIDDEN_DESKTOP)
print(macbg.start_ghost(wait=8))
ghost_offset = os.path.getsize(macbg.EV_FILE) if os.path.exists(macbg.EV_FILE) else 0
threading.Thread(target=claude_camera, daemon=True).start()
time.sleep(1)

# ------------------------------------------------------------------ Claude's work: one go, no stops
progress = {"notes": 0, "done": False}


def claude_work():
    time.sleep(1.6)
    claude_says("Сделаю. Отчёт — в своём TextEdit, тебе он не помешает. Потом допишу заметки.")
    time.sleep(2.2)
    claude_says("Открываю TextEdit для отчёта", step=True)
    report = "/tmp/gd-demo/Отчёт.txt"
    open(report, "w").close()
    print(hidden.launch(report), flush=True)
    time.sleep(1.2)
    hw = [w for w in hidden.list_windows() if "Отч" in w["title"]] or hidden.list_windows()
    hwid = hw[0]["hwnd"]
    print("hidden copy on screen:", [w["title"] for w in hidden._windows()
                                     if w["pid"] in hidden.my_pids and w["on_screen"]], flush=True)
    view.update(rect=hidden._win_info(hwid)["rect"], hidden=True, wid=hwid)
    ev("claude_win", wid=hwid, label="TextEdit Claude · скрыт от тебя")
    el = hidden.element(hidden.find(hwid, type="AXTextArea")[0]["ref"])
    text = ("Отчёт за неделю\n\nПродажи: 1 240 шт. (+12%)\nНовые клиенты: 38\nВозвраты: 2\n"
            "Средний чек: 2 350 ₽\nЛучший день: суббота\nИтог: неделя лучше прошлой\n")
    for k in range(0, len(text) + 1):
        AX.AXUIElementSetAttributeValue(el, "AXValue", text[:k])
        b = hidden._caret_box(el, k)
        if b:
            ev("claude_caret", wid=hwid, x=b[0], y=b[1], h=b[2])
        time.sleep(0.07)
    time.sleep(0.8)
    claude_says("Отчёт готов. Теперь твои заметки", step=True)
    time.sleep(1.0)
    uw = [w for w in user.list_windows("Заметки") if w["pid"] == te_pid][0]["hwnd"]
    view.update(rect=None, hidden=False, wid=uw)
    ev("claude_win", wid=uw, label="Твои заметки · под эфиром")
    ua = user.find(uw, type="AXTextArea")[0]
    for item in ("забрать посылку", "позвонить бабушке", "записаться к стоматологу",
                 "купить подарок Лене", "оплатить интернет", "вернуть книгу в библиотеку"):
        user.set_text(ua["ref"], f"- {item}\n", append=True)
        progress["notes"] += 1
        print("Claude added:", item, flush=True)
        time.sleep(random.uniform(0.9, 1.6))
    claude_says("Готово: отчёт в Отчёт.txt, в заметках 7 дел. Твои окна не трогал.")
    progress["done"] = True


def wait_for(cond, timeout, label):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    print("TIMEOUT waiting for", label, flush=True)
    return False


# ------------------------------------------------------------------ 1. the person gives Claude the task
ev("start")
caption("Вечер. Эфир, заметки и чат с Claude.")
time.sleep(3.0)
caption("Пишешь Claude задачу. Обычными словами.")
user_click_at(kx + kw * 0.5, ky + kh - 45)      # into the message box
activate(chat_pid)
time.sleep(0.6)
TASK = ("Сделай отчёт за неделю в отдельном файле и допиши мне в заметки дела на выходные: "
        "посылка, бабушка, стоматолог, подарок Лене, интернет, книга в библиотеку")
human_type(TASK, typo_at=31)
time.sleep(0.4)
if chat["typed"] < len(TASK) // 2:                # the keys did not reach the page: let it type itself
    print("keyboard did not reach the chat, typed:", chat["typed"], flush=True)
    chat["type_now"] = TASK
else:
    key_code(36)                                  # Return
wait_for(lambda: chat["sent"], 30, "the message")
ev("task")
threading.Thread(target=claude_work, daemon=True).start()
time.sleep(3.6)                                   # the answer comes in

# ------------------------------------------------------------------ 2. back to the stream, full screen
caption("И возвращаешься к эфиру.")
user_click_at(cx + cw * 0.5, cy + 12)
activate(chrome_pid)
time.sleep(0.4)
user_click_at(*fs_button())
stream_fill(True)
time.sleep(0.6)
glide_mouse(W * 0.55, H * 0.45, 0.7)
wait_for(lambda: view.get("hidden"), 30, "the hidden TextEdit")
caption("Отчёт Claude пишет в своём TextEdit. На твоём экране его нет.")

# ------------------------------------------------------------------ 3. Claude in the notes; the person peeks
wait_for(lambda: progress["notes"] >= 1, 90, "the notes")
caption("Теперь он пишет в твои заметки. Они под эфиром, там и остаются.")
wait_for(lambda: progress["notes"] >= 2, 30, "second item")
time.sleep(0.6)
caption("Захотел посмотреть — свернул эфир и открыл заметки.")
user_click_at(*fs_button(full=True))
stream_fill(False)
time.sleep(1.0)
user_click_at(nx + nw * 0.3, ny + 12)
activate(te_pid)
time.sleep(0.4)
caption("Он пишет прямо при тебе. Мышь и клавиатура у тебя.")
wait_for(lambda: progress["notes"] >= 4, 30, "fourth item")
time.sleep(1.4)
caption("Вернулся к эфиру. Claude не остановился.")
user_click_at(cx + cw * 0.5, cy + 12)
activate(chrome_pid)
time.sleep(0.4)
user_click_at(*fs_button())
stream_fill(True)
time.sleep(0.6)
glide_mouse(W * 0.55, H * 0.45, 0.6)

# ------------------------------------------------------------------ 4. done
wait_for(lambda: progress["done"], 60, "the end of the work")
time.sleep(2.0)
caption("Готово. Глянул ответ — и обратно к эфиру.")
user_click_at(*fs_button(full=True))
stream_fill(False)
time.sleep(4.0)
caption("Всё это время мышь и клавиатура были у тебя.")
time.sleep(3.2)
ev("end")
view["stop"] = True
time.sleep(0.3)
print("notes file:", open(notes).read(), flush=True)

with open(macbg.EV_FILE, "rb") as f:
    f.seek(ghost_offset)
    open(os.path.join(OUT, "ghost_events.jsonl"), "wb").write(f.read())
