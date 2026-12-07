"""The scenario filmed for the GhostDesk video (Windows), with two cameras like the Mac one:
  - the whole screen, as the user sees it (record_win.py, separate process),
  - Claude's own view: a live picture of the window Claude is working in, even when that window
    is on Claude's hidden desktop or covered by Chrome (thread below, OUT/claude + claude.jsonl).
A real Claude Code (in a console on the left) does the work through GhostDesk; the "user" types the
task like a person, watches a stream full screen, peeks at the notes while Claude writes there, goes
back. The scenario reacts to what Claude really does (GhostDesk's event log), nothing is staged:
  1. Claude writes a report in its own Notepad on the hidden desktop (nothing on the user's screen),
  2. then adds six items to the user's notes behind Chrome (orange caret, mouse untouched)."""
import ctypes
import ctypes.wintypes as wt
import faulthandler
import json
import os
import random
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


# ------------------------------------------------------------------ a person's keyboard
class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("ki", KEYBDINPUT), ("pad", ctypes.c_ubyte * 8)]


def _send(vk=0, scan=0, flags=0):
    for up in (0, 2):
        i = INPUT(1, KEYBDINPUT(vk, scan, flags | up, 0, 0))
        ctypes.windll.user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))
        time.sleep(0.012)


def human_type(text, typo_at=None):
    """Types like a person: uneven speed, short stops after words and commas, one typo fixed."""
    rnd = random.Random(7)
    for i, ch in enumerate(text):
        if typo_at is not None and i == typo_at:
            _send(scan=ord("ф"), flags=4)          # a wrong key, noticed, erased
            time.sleep(0.32)
            _send(vk=0x08)
            time.sleep(0.18)
        _send(scan=ord(ch), flags=4)              # KEYEVENTF_UNICODE
        d = min(0.32, max(0.045, rnd.gauss(0.095, 0.035)))
        if ch == " ":
            d += rnd.uniform(0.02, 0.12)
        if ch in ",.:":
            d += rnd.uniform(0.25, 0.5)
        time.sleep(d)


# ------------------------------------------------------------------ what Claude is doing (GhostDesk's own log)
ghost_pos = {"n": 0}
claude = {"notes_clicks": 0, "notes_first": None, "last_notes": 0.0}


def poll_ghost():
    """New GhostDesk events since the last call; counts Claude's typing steps in the user's notes."""
    try:
        with open(winbg.EV_FILE, "r", encoding="utf-8") as f:
            f.seek(ghost_pos["n"])
            data = f.read()
            ghost_pos["n"] = f.tell()
    except FileNotFoundError:
        return
    for line in data.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("hwnd") == notes_win:
            claude["last_notes"] = time.time()
            if claude["notes_first"] is None:
                claude["notes_first"] = time.time()
            if e.get("kind") == "click":
                claude["notes_clicks"] += 1
                print("Claude types into the notes:", claude["notes_clicks"], flush=True)


def wait_until(cond, timeout, label):
    end = time.time() + timeout
    while time.time() < end:
        poll_ghost()
        if cond():
            return True
        time.sleep(0.1)
    print("TIMEOUT waiting for", label, flush=True)
    return False


def hidden_caret_watch(wid):
    """Claude's caret in its hidden Notepad (GhostDesk shows that one only in its viewer)."""
    el = None
    while not view["stop"] and view["wid"] == wid:
        try:
            if el is None:
                found = hidden.find(wid, type="Document") or hidden.find(wid, type="Edit")
                el = hidden.element(found[0]["ref"]) if found else None
            if el is not None:
                b = hidden._caret_box(el, None)
                if b:
                    ev("claude_caret", wid=wid, x=b[0], y=b[1], h=b[2])
        except Exception as e:  # noqa: BLE001
            print("hidden caret:", repr(e), flush=True)
            el = None
            time.sleep(0.4)
        time.sleep(0.06)


# ------------------------------------------------------------------ the user's own setup
os.makedirs(r"C:\gd-demo\work", exist_ok=True)
notes = r"C:\gd-demo\Заметки.txt"
with open(notes, "w", encoding="utf-8-sig", newline="") as f:
    f.write("Список на выходные\r\n\r\n- купить молоко")
open(r"C:\gd-demo\Отчёт.txt", "w", encoding="utf-8-sig").close()

# layout: Claude Code on the left, the stream on the right, the notes behind the stream
kx, ky, kw, kh = 24, int(H * 0.30), int(W * 0.345), int(H * 0.62)
cx, cy, cw, ch = int(W * 0.375), 64, int(W * 0.605), int(H * 0.84)
nx, ny, nw, nh = 24, 40, int(W * 0.52), int(H * 0.62)

subprocess.Popen(["notepad.exe", notes])
notes_win = wait_window("Заметки")
place(notes_win, nx, ny, nw, nh)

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
time.sleep(3)
place(chrome_win, cx, cy, cw, ch)

# the real Claude Code, allowed nothing but GhostDesk, with the filming instructions
work = r"C:\gd-demo\work"
with open(os.path.join(work, "mcp.json"), "w", encoding="utf-8") as f:
    json.dump({"mcpServers": {"ghostdesk": {"command": sys.executable,
                                            "args": [os.path.join(ROOT, "server", "main.py")],
                                            "env": {"GHOSTDESK_BUTTON": "0"}}}}, f)
shutil.copy(os.path.join(HERE, "claude_rules.md"), os.path.join(work, "rules.md"))
cfg_path = os.path.join(os.path.expanduser("~"), ".claude.json")
cfg = json.load(open(cfg_path, encoding="utf-8")) if os.path.exists(cfg_path) else {}
cfg.update(hasCompletedOnboarding=True, theme="dark", numStartups=3, hasSeenTasksHint=True)
proj = {"hasTrustDialogAccepted": True, "hasCompletedProjectOnboarding": True, "allowedTools": []}
cfg.setdefault("projects", {}).update({work.replace("\\", "/"): proj, work: proj})
json.dump(cfg, open(cfg_path, "w", encoding="utf-8"))

consoles_before = set(top_windows())
cmdline = ('title Claude Code & claude --model sonnet --tools "" --mcp-config mcp.json --strict-mcp-config '
           '--allowedTools mcp__ghostdesk --permission-mode dontAsk --append-system-prompt-file rules.md')
subprocess.Popen(["cmd.exe", "/k", cmdline], cwd=work, creationflags=subprocess.CREATE_NEW_CONSOLE)
term_win = None
for _ in range(80):
    new = [h for h in top_windows() if h not in consoles_before and win32gui.GetClassName(h) in
           ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS")]
    if new:
        term_win = new[0]
        break
    time.sleep(0.25)
print("Claude Code window:", term_win, win32gui.GetClassName(term_win) if term_win else None, flush=True)
place(term_win, kx, ky, kw, kh)
time.sleep(12)                                   # Claude Code starts and connects GhostDesk
place(term_win, kx, ky, kw, kh)
activate(chrome_win)
time.sleep(1.0)
win32api.SetCursorPos((int(cx + cw * 0.55), int(cy + ch * 0.45)))

print(winbg.start_ghost(wait=10), flush=True)
ghost_offset = os.path.getsize(winbg.EV_FILE) if os.path.exists(winbg.EV_FILE) else 0
ghost_pos["n"] = ghost_offset
threading.Thread(target=claude_camera, daemon=True).start()
time.sleep(1)

# ------------------------------------------------------------------ 1. the person gives Claude the task
ev("start")
caption("Вечер. Эфир, заметки и Claude Code слева.")
time.sleep(3.0)
caption("Пишешь Claude задачу. Обычными словами.")
user_click_at(kx + kw * 0.5, ky + kh * 0.6)
activate(term_win)
time.sleep(0.6)
human_type("Сделай отчёт за неделю в отдельном блокноте и допиши мне в заметки дела на выходные: "
           "посылка, бабушка, стоматолог, подарок Лене, интернет, книга в библиотеку. Я пока посмотрю эфир",
           typo_at=31)
time.sleep(0.5)
_send(vk=0x0D)
ev("task")
time.sleep(1.2)

# ------------------------------------------------------------------ 2. back to the stream, full screen
caption("И возвращаешься к эфиру.")
user_click_at(cx + cw * 0.5, cy + 14)
activate(chrome_win)
time.sleep(0.5)
user_click_at(*fs_button())
time.sleep(0.8)
glide_mouse(W * 0.55, H * 0.45, 0.7)

# ------------------------------------------------------------------ 3. Claude's own Notepad, hidden
hwid = None
end = time.time() + 120
while time.time() < end and not hwid:
    poll_ghost()
    hw = [w for w in hidden.list_windows() if "Отч" in w["title"]]
    hwid = hw[0]["hwnd"] if hw else None
    time.sleep(0.2)
print("hidden Notepad:", hwid, "on the user's screen:", bool(top_windows(title="Отч")), flush=True)
if hwid:
    view.update(wid=hwid, hidden=True)
    ev("claude_win", wid=hwid, label="Блокнот Claude · скрыт от тебя")
    threading.Thread(target=hidden_caret_watch, args=(hwid,), daemon=True).start()
    caption("Отчёт Claude пишет в своём Блокноте. На твоём экране его нет.")

# ------------------------------------------------------------------ 4. Claude in the user's notes, behind the stream
wait_until(lambda: claude["notes_first"] is not None, 150, "Claude in the notes")
view.update(wid=notes_win, hidden=False)
ev("claude_win", wid=notes_win, label="Твои заметки · под эфиром")
caption("Теперь твои заметки. Они под эфиром, и там и остаются.")
threading.Timer(1.5, report_front, args=("Claude types behind the stream",)).start()
wait_until(lambda: claude["notes_clicks"] >= 2, 60, "second item")
time.sleep(1.0)

# ------------------------------------------------------------------ 5. the person peeks, Claude goes on
caption("Захотел посмотреть — свернул эфир и открыл заметки.")
user_click_at(*fs_button(full=True))
time.sleep(0.8)
user_click_at(nx + nw * 0.3, ny + 14)
time.sleep(0.6)
caption("Он пишет прямо при тебе. Мышь у тебя.")
threading.Timer(1.5, report_front, args=("the person watches Claude type",)).start()
wait_until(lambda: claude["notes_clicks"] >= 4, 60, "fourth item")
time.sleep(1.5)
caption("Вернулся к эфиру. Claude не остановился.")
user_click_at(cx + cw * 0.5, cy + 14)
time.sleep(0.4)
user_click_at(*fs_button())
time.sleep(0.8)
glide_mouse(W * 0.55, H * 0.45, 0.6)
report_front("back on the stream")

# ------------------------------------------------------------------ 6. done: a look at Claude's answer
wait_until(lambda: claude["notes_clicks"] >= 6, 90, "the last item")
wait_until(lambda: time.time() - claude["last_notes"] > 5, 30, "Claude's answer")
caption("Готово. Глянул ответ — и обратно к эфиру.")
user_click_at(*fs_button(full=True))
time.sleep(4.0)
caption("Всё это время мышь и клавиатура были у тебя.")
time.sleep(3.5)
ev("end")
view["stop"] = True
time.sleep(0.3)
print("notes now:", open(notes, encoding="utf-8-sig").read() if os.path.exists(notes) else "?", flush=True)
try:
    print("notes window text:", user.read_text(window=str(notes_win))[:400], flush=True)
except Exception as e:  # noqa: BLE001
    print("notes read:", e, flush=True)

with open(winbg.EV_FILE, "rb") as f:
    f.seek(ghost_offset)
    open(os.path.join(OUT, "ghost_events.jsonl"), "wb").write(f.read())
shutil.copy(winbg.EV_FILE, os.path.join(OUT, "ghost_all.jsonl"))
