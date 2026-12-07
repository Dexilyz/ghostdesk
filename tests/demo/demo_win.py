"""The scenario filmed for the GhostDesk video (Windows), with two cameras like the Mac one:
  - the whole screen, as the user sees it (record_win.py, separate process),
  - Claude's own view: a live picture of the window Claude is working in, even when that window
    is on Claude's hidden desktop or covered by Chrome (thread below, OUT/claude + claude.jsonl).
The "user" watches a stream in Chrome while Claude works:
  1. in its own Notepad, started on the hidden desktop (nothing appears on the user's screen),
  2. in the user's notes window behind Chrome (orange caret, letter by letter, mouse untouched),
  3. the user switches to the notes and watches, then goes back to the stream."""
import ctypes
import ctypes.wintypes as wt
import faulthandler
import json
import os
import shutil
import subprocess
import sys
import threading
import time

faulthandler.dump_traceback_later(240, exit=True)
sys.stdout.reconfigure(encoding="utf-8")

os.environ["GHOSTDESK_BUTTON"] = "0"           # no taskbar button on the film machine
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "server", "win"))
import win32api  # noqa: E402
import win32con  # noqa: E402
import win32gui  # noqa: E402
import win32process  # noqa: E402
import winbg  # noqa: E402

OUT = sys.argv[1]
HERE = os.path.dirname(os.path.abspath(__file__))
log = open(os.path.join(OUT, "events.jsonl"), "w", encoding="utf-8")
W, H = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)
lock = threading.Lock()
dwm = ctypes.windll.dwmapi


def ev(kind, **kw):
    kw.update(kind=kind, t=time.time())
    if kind != "claude_caret":
        print("EV", kind, kw.get("text", kw.get("label", "")), flush=True)
    with lock:
        log.write(json.dumps(kw, ensure_ascii=False) + "\n")
        log.flush()


def caption(text, focus=None, zoom=1.0):
    ev("caption", text=text, focus=focus or [W / 2, H / 2], zoom=zoom)


def top_windows(pid=None, title=""):
    out = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h) and title in win32gui.GetWindowText(h):
            if pid is None or win32process.GetWindowThreadProcessId(h)[1] == pid:
                out.append(h)
    win32gui.EnumWindows(cb, None)
    return out


def wait_window(title, timeout=30, cls=None):
    end = time.time() + timeout
    while time.time() < end:
        for h in top_windows(title=title):
            if cls is None or win32gui.GetClassName(h) == cls:
                return h
        time.sleep(0.25)
    raise RuntimeError(f"no window {title!r}")


def place(h, x, y, w, hh):
    win32gui.ShowWindow(h, win32con.SW_RESTORE)
    win32gui.SetWindowPos(h, 0, x, y, w, hh, win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)


def activate(h):
    win32api.keybd_event(0x12, 0, 0, 0)          # an Alt tap lets this script switch windows
    try:
        win32gui.SetForegroundWindow(h)
    finally:
        win32api.keybd_event(0x12, 0, 2, 0)


def glide_mouse(x, y, dur=0.8):
    x0, y0 = win32api.GetCursorPos()
    n = max(1, int(dur * 60))
    for i in range(1, n + 1):
        k = i / n
        k = k * k * (3 - 2 * k)
        win32api.SetCursorPos((int(x0 + (x - x0) * k), int(y0 + (y - y0) * k)))
        time.sleep(dur / n)


def user_click_at(x, y, dur=0.8):
    """The person at the computer: glides their real mouse to (x, y) and clicks there."""
    glide_mouse(x, y, dur)
    ev("user_click", x=x, y=y)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.06)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def report_front(label):
    """Proof for the log: which window is in front, is Chrome still above the notes, the ghost."""
    fg = win32gui.GetForegroundWindow()
    z, h = [], win32gui.GetTopWindow(0)
    while h:
        if h in (notes_win, chrome_win):
            z.append("notes" if h == notes_win else "chrome")
        h = win32gui.GetWindow(h, win32con.GW_HWNDNEXT)
    ghosts = []

    def cb(h, _):
        if win32gui.GetClassName(h) == "ClaudeGhostCursor":
            ghosts.append((win32gui.GetWindowText(h), bool(win32gui.IsWindowVisible(h)), win32gui.GetWindowRect(h)))
    win32gui.EnumWindows(cb, None)
    print(f"[{label}] front: {win32gui.GetWindowText(fg)!r}  order: {z}  ghost: {ghosts}", flush=True)


def frame_rect(h):
    """The visible frame (without the invisible resize borders) in screen pixels."""
    r = wt.RECT()
    if dwm.DwmGetWindowAttribute(wt.HWND(h), 9, ctypes.byref(r), ctypes.sizeof(r)) == 0:
        return [r.left, r.top, r.right - r.left, r.bottom - r.top]
    l, t, rr, b = win32gui.GetWindowRect(h)
    return [l, t, rr - l, b - t]


# ------------------------------------------------------------------ Claude's camera
view = {"wid": None, "stop": False, "hidden": False}
os.makedirs(os.path.join(OUT, "claude"), exist_ok=True)
clog = open(os.path.join(OUT, "claude.jsonl"), "w")
hidden = winbg.WinBG(winbg.HIDDEN_DESKTOP)
user = winbg.WinBG(None)


def fs_button(full=False):
    if full:
        return W - 50, H - 43
    l, t, w, h = frame_rect(chrome_win)
    return l + w - 50, t + h - 43


def claude_camera():
    n = 0
    while not view["stop"]:
        t0 = time.time()
        wid = view["wid"]
        if wid:
            try:
                l, t, rr, b = win32gui.GetWindowRect(wid)
                fr = frame_rect(wid)
                if view["hidden"]:
                    img = hidden._desk_pool.submit(winbg._grab, wid, rr - l, b - t).result()
                else:
                    img = winbg._grab(wid, rr - l, b - t)
                img = img.crop((fr[0] - l, fr[1] - t, fr[0] - l + fr[2], fr[1] - t + fr[3]))
                name = f"{n:05d}.jpg"
                img.save(os.path.join(OUT, "claude", name), quality=90)
                with lock:
                    clog.write(json.dumps({"t": t0, "f": name, "wid": wid, "rect": fr,
                                           "w": img.width, "h": img.height}) + "\n")
                    clog.flush()
                n += 1
            except Exception as e:  # noqa: BLE001
                print("claude camera:", repr(e), flush=True)
        time.sleep(max(0.0, 1 / 24 - (time.time() - t0)))


def type_hidden(el, wid, text, per_char=0.085, at_char=None):
    p = hidden._pattern(el, winbg.P_VALUE, winbg.UIA.IUIAutomationValuePattern)
    cur = p.CurrentValue or ""
    for k in range(0, len(text) + 1):
        if k:
            p.SetValue(cur + text[:k])
        b = hidden._caret_box(el, None)
        if b:
            ev("claude_caret", wid=wid, x=b[0], y=b[1], h=b[2])
        if at_char and k == at_char[0]:
            caption(at_char[1])
        time.sleep(per_char)


# ------------------------------------------------------------------ the user's own setup
os.makedirs(r"C:\gd-demo", exist_ok=True)
notes = r"C:\gd-demo\Заметки.txt"
with open(notes, "w", encoding="utf-8-sig", newline="") as f:
    f.write("Список на выходные\r\n\r\n- купить молоко")
subprocess.Popen(["notepad.exe", notes])
notes_win = wait_window("Заметки")
nx, ny, nw, nh = 60, 110, int(W * 0.46), int(H * 0.62)
place(notes_win, nx, ny, nw, nh)

cx, cy, cw, ch = int(W * 0.30), 70, int(W * 0.66), int(H * 0.80)
chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
os.makedirs(r"C:\gd-demo\chrome\Default", exist_ok=True)
with open(r"C:\gd-demo\chrome\Default\Preferences", "w") as f:
    json.dump({"translate": {"enabled": False}, "translate_blocked_languages": ["ru", "en"],
               "browser": {"has_seen_welcome_page": True}}, f)
page = "file:///" + os.path.join(HERE, "page.html").replace("\\", "/")
subprocess.Popen([chrome, "--no-first-run", "--no-default-browser-check", r"--user-data-dir=C:\gd-demo\chrome",
                  "--disable-features=Translate,TranslateUI", "--disable-translate", "--lang=ru",
                  f"--app={page}", f"--window-position={cx},{cy}", f"--window-size={cw},{ch}"])
chrome_win = wait_window("Lo-fi", cls="Chrome_WidgetWin_1")
time.sleep(4)
place(chrome_win, cx, cy, cw, ch)

# the user's Claude chat, at the left, where they will type the task
kx, ky, kw, kh = 40, int(H * 0.34), int(W * 0.24), int(H * 0.52)
os.makedirs(r"C:\gd-demo\chat\Default", exist_ok=True)
shutil.copy(r"C:\gd-demo\chrome\Default\Preferences", r"C:\gd-demo\chat\Default\Preferences")
chat = "file:///" + os.path.join(HERE, "chat.html").replace("\\", "/")
subprocess.Popen([chrome, "--no-first-run", "--no-default-browser-check", r"--user-data-dir=C:\gd-demo\chat",
                  "--disable-features=Translate,TranslateUI", "--lang=ru",
                  f"--app={chat}", f"--window-position={kx},{ky}", f"--window-size={kw},{kh}"])
chat_win = wait_window("Claude", cls="Chrome_WidgetWin_1")
time.sleep(3)
place(chat_win, kx, ky, kw, kh)
activate(chrome_win)
time.sleep(1.0)
win32api.SetCursorPos((int(cx + cw * 0.55), int(cy + ch * 0.45)))   # the user's mouse rests on the player

print(winbg.start_ghost(wait=10), flush=True)
ghost_offset = os.path.getsize(winbg.EV_FILE) if os.path.exists(winbg.EV_FILE) else 0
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
activate(chat_win)
time.sleep(5.9)
ev("task")
caption("Claude отвечает — и уходит работать в фон.", focus=chat_c, zoom=1.9)
time.sleep(2.9)
caption("А ты — обратно к эфиру.")
user_click_at(cx + cw * 0.5, cy + 14)  # back to the stream
activate(chrome_win)
time.sleep(0.5)
caption("И разворачиваешь эфир на весь экран.")
user_click_at(*fs_button())
time.sleep(0.8)
glide_mouse(W * 0.55, H * 0.45, 0.7)
time.sleep(1.2)

# ------------------------------------------------------------------ 2. Claude's own hidden Notepad
caption("Claude открывает Блокнот. Только для себя.")
report = r"C:\gd-demo\Отчёт.txt"
open(report, "w", encoding="utf-8-sig").close()
print(hidden.launch(report), flush=True)
hw = None
for _ in range(60):
    hw = [w for w in hidden.list_windows() if "Отч" in w["title"]]
    if hw:
        break
    time.sleep(0.25)
hwid = hw[0]["hwnd"]
print("hidden Notepad on the user's screen:", bool(top_windows(title="Отч")), flush=True)
view.update(wid=hwid, hidden=True)
ev("claude_win", wid=hwid, label="Блокнот · скрыт от тебя")
area = (hidden.find(hwid, type="Edit") or hidden.find(hwid, type="Document"))[0]
el = hidden.element(area["ref"])
time.sleep(0.8)
type_hidden(el, hwid, "Отчёт за неделю\r\n\r\nПродажи: 1 240 шт. (+12%)\r\nНовые клиенты: 38\r\n"
                      "Возвраты: 2\r\nИтог: неделя лучше прошлой\r\n",
            at_char=(40, "На твоём экране — ничего нового."))
time.sleep(2.0)

# ------------------------------------------------------------------ 3. Claude in the user's window behind Chrome
view.update(wid=notes_win, hidden=False)
ev("claude_win", wid=notes_win, label="Твои заметки · за окном Chrome")
caption("Он дописывает твои заметки. Они за окном Chrome.")
time.sleep(1.4)
ua = (user.find(notes_win, type="Edit") or user.find(notes_win, type="Document"))[0]
report_front("before Claude types behind Chrome")
threading.Timer(1.6, report_front, args=("while Claude types",)).start()
user.set_text(ua["ref"], "\r\n- забрать посылку\r\n- позвонить бабушке", append=True)
report_front("after Claude typed behind Chrome")
caption("Оранжевая каретка — это пишет Claude. Твоя мышь на месте.",
        focus=[W * 0.55, H * 0.45], zoom=1.35)
time.sleep(3.2)

# ------------------------------------------------------------------ 4. the user switches to the notes
caption("Свернёшь эфир — и переключишься на заметки.")
user_click_at(*fs_button(full=True))
time.sleep(0.8)
user_click_at(nx + nw * 0.5, ny + 14)          # the person clicks the notes' title bar
caption("Видно, как он пишет.", focus=[nx + nw * 0.24, ny + nh * 0.22], zoom=2.3)
time.sleep(1.2)
threading.Timer(1.2, report_front, args=("the person watches Claude type",)).start()
user.set_text(ua["ref"], "\r\n- записаться к стоматологу", append=True)
time.sleep(2.6)

# ------------------------------------------------------------------ 5. back to the stream
caption("Вернулся к эфиру. Claude продолжает.")
user_click_at(cx + cw * 0.5, cy + 14)          # and back to the stream
time.sleep(0.4)
user_click_at(*fs_button())                     # and full screen again
time.sleep(0.8)
glide_mouse(W * 0.55, H * 0.45, 0.6)
time.sleep(0.4)
report_front("back on the stream")
user.set_text(ua["ref"], "\r\n\r\nГотово: 4 дела в списке", append=True)
time.sleep(2.6)
caption("Claude — в фоне. Ты — на переднем плане.")
time.sleep(3.8)
ev("end")
view["stop"] = True
time.sleep(0.3)

with open(winbg.EV_FILE, "rb") as f:
    f.seek(ghost_offset)
    open(os.path.join(OUT, "ghost_events.jsonl"), "wb").write(f.read())
shutil.copy(winbg.EV_FILE, os.path.join(OUT, "ghost_all.jsonl"))
