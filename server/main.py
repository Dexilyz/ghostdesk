"""GhostDesk MCP server: Claude works in desktop apps in the background, on Windows and macOS.
No real mouse, no real keyboard, no focus stealing.

Two worlds:
  hidden=False - the user's own open windows
  hidden=True  - Claude's own copies of programs, never shown on screen
                 (Windows: a separate invisible desktop; macOS: launched hidden with `open -g -j`)
Refs from ui_tree/ui_find start with 'e' (user's windows) or 'h' (hidden) and route themselves."""
import asyncio
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
IS_MAC = sys.platform == "darwin"
sys.path.insert(0, os.path.join(HERE, "mac" if IS_MAC else "win"))

from mcp.server.fastmcp import FastMCP, Image  # noqa: E402

# import the backend on the main thread (Windows: COM init here must not touch worker threads)
if IS_MAC:
    from macbg import MacBG as Backend, HIDDEN_DESKTOP, EV_DIR  # noqa: E402
else:
    from winbg import WinBG as Backend, HIDDEN_DESKTOP, EV_DIR  # noqa: E402

HIDDEN_ACTIVE = os.path.join(EV_DIR, "hidden.active")


def mark_hidden_work():
    """Tells the «Показать, где Claude» button that Claude is busy out of sight right now."""
    try:
        with open(HIDDEN_ACTIVE, "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass

_state = {}


# Windows: Claude's own programs open on the user's desktop as taskbar buttons behind their windows,
# so the user can click one and watch (GHOSTDESK_HIDDEN_DESKTOP=1: the old invisible desktop instead)
OWN_ON_DESKTOP = not IS_MAC and os.environ.get("GHOSTDESK_HIDDEN_DESKTOP", "0") != "1"


def _init(key, desktop):
    def f():
        if key and OWN_ON_DESKTOP:
            _state[key] = Backend(None, own=True)
        else:
            _state[key] = Backend(desktop)
    return f


# each world gets one thread that owns its accessibility object (and, on Windows, its desktop)
_pools = {
    False: ThreadPoolExecutor(max_workers=1, initializer=_init(False, None)),
    True: ThreadPoolExecutor(max_workers=1, initializer=_init(True, HIDDEN_DESKTOP)),
}


async def run(hidden, fn_name, *a, **kw):
    if hidden and not OWN_ON_DESKTOP:
        mark_hidden_work()
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_pools[bool(hidden)],
                                      lambda: getattr(_state[bool(hidden)], fn_name)(*a, **kw))


def by_ref(ref):
    return ref.startswith("h")


def j(x):
    return x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, indent=1)


KEYS = "'cmd+s', 'enter', 'tab tab'" if IS_MAC else "'ctrl+s', 'enter', 'f5 tab', 'alt+f4'"

with open(os.path.join(HERE, "instructions.txt"), encoding="utf-8") as _f:
    INSTRUCTIONS = _f.read()
mcp = FastMCP("ghostdesk", instructions=INSTRUCTIONS)


@mcp.tool()
async def list_windows(filter: str = "", hidden: bool = False) -> str:
    """Top-level windows: id (hwnd), title, process, minimized. filter = part of title or process name.
    hidden=True lists Claude's own hidden programs."""
    return j(await run(hidden, "list_windows", filter))


@mcp.tool()
async def launch(target: str, args: str = "", hidden: bool = True, cwd: str = "") -> str:
    """Start a program or file as Claude's own window. Keep hidden=True (default): on Windows it opens
    as a taskbar button behind the user's windows, never focused, so the user can click it to watch;
    on macOS it starts hidden (the user can bring it up from the Dock). target = exe path or name on
    PATH (Windows), app name or path (macOS), or a file. Web pages: chrome_open. hidden=False starts it
    in front of the user - only when they asked for that."""
    return await run(hidden, "launch", target, args, True, cwd or None)


@mcp.tool()
async def ui_tree(window: str = "", depth: int = 6, max_nodes: int = 400,
                  only_interactive: bool = False, root_ref: str = "", hidden: bool = False) -> str:
    """Accessibility tree of a window (or the subtree under root_ref). Lines have a ref like [e12]/[h12],
    control type, name, value, rect (screen x,y,w,h) and 'can' = invoke/toggle/select/expand/value/text/
    scroll/range."""
    h = by_ref(root_ref) if root_ref else hidden
    return await run(h, "tree", window, depth, max_nodes, only_interactive, root_ref or None)


@mcp.tool()
async def ui_find(window: str = "", name: str = "", type: str = "", automation_id: str = "",
                  root_ref: str = "", limit: int = 30, exact: bool = False, hidden: bool = False) -> str:
    """Search all descendants by name/value substring, control type (Button, Edit, ListItem, MenuItem,
    Document...) or automation id. Returns refs."""
    h = by_ref(root_ref) if root_ref else hidden
    return j(await run(h, "find", window, name, type, automation_id, root_ref or None, limit, exact))


@mcp.tool()
async def ui_click(ref: str, how: str = "auto") -> str:
    """Activate an element through its own API, no cursor.
    how: auto | invoke | toggle | select | expand | default | post."""
    return await run(by_ref(ref), "click", ref, how)


@mcp.tool()
async def ui_set_text(ref: str, text: str, append: bool = False) -> str:
    """Put text into an edit/field without the keyboard (replaces unless append)."""
    return await run(by_ref(ref), "set_text", ref, text, append)


@mcp.tool()
async def ui_read(ref: str = "", window: str = "", max_chars: int = 20000, hidden: bool = False) -> str:
    """Read text of one element (ref) or all text of a whole window."""
    h = by_ref(ref) if ref else hidden
    return await run(h, "read_text", ref or None, window or None, max_chars)


@mcp.tool()
async def ui_scroll(ref: str, direction: str = "down", amount: int = 3) -> str:
    """Scroll a scrollable element (down|up|left|right|page_down|page_up) or scroll an item into view."""
    return await run(by_ref(ref), "scroll", ref, direction, amount)


@mcp.tool()
async def ui_set_range(ref: str, value: float) -> str:
    """Set a slider / range value."""
    return await run(by_ref(ref), "set_range", ref, value)


@mcp.tool()
async def ui_wait_for(window: str, name: str, type: str = "", timeout: float = 10.0,
                      hidden: bool = False) -> str:
    """Wait until an element whose name contains `name` appears; returns it with a ref."""
    return j(await run(hidden, "wait_for", window, name, type, timeout))


@mcp.tool()
async def window_snapshot(window: str = "", ref: str = "", max_side: int = 1400, hidden: bool = False):
    """Picture of a window even when it is behind others or hidden. With ref: only that element.
    Pixel coords / scale -> post_click coords."""
    h = by_ref(ref) if ref else hidden
    png, scale, size = await run(h, "snapshot", window or None, ref or None, max_side)
    return [Image(data=png, format="png"),
            f"window {size[0]}x{size[1]}, image scale {scale:.3f} (post_click x = image_x / {scale:.3f})"]


@mcp.tool()
async def window_action(window: str, action: str, x: int = None, y: int = None,
                        w: int = None, h: int = None, hidden: bool = False) -> str:
    """minimize | restore (no focus) | maximize | close | move (x,y,w,h) | to_back |
    focus (the only one that takes the user's focus - avoid)."""
    return await run(hidden, "window_action", window, action, x, y, w, h)


@mcp.tool()
async def post_click(window: str, x: int, y: int, button: str = "left", double: bool = False,
                     hidden: bool = False) -> str:
    """Click straight into the window at (x,y) window pixels; the real cursor stays put.
    For canvases with no accessibility tree. Some apps (DirectX games) ignore it."""
    return await run(hidden, "post_click", window, x, y, button, double)


@mcp.tool()
async def post_wheel(window: str, x: int, y: int, clicks: int = -3, hidden: bool = False) -> str:
    """Mouse wheel into the window at (x,y). Negative = down."""
    return await run(hidden, "post_wheel", window, x, y, clicks)


@mcp.tool()
async def post_text(window: str, text: str, hidden: bool = False) -> str:
    """Type text into the window's focused control, no real keyboard."""
    return await run(hidden, "post_text", window, text)


@mcp.tool(description=f"Key combos to a window, no real keyboard: {KEYS}.")
async def post_keys(window: str, keys: str, hidden: bool = False) -> str:
    return await run(hidden, "post_keys", window, keys)


@mcp.tool()
async def clipboard(text: str = None) -> str:
    """Read the clipboard (no text) or set it (text). Shared with the user - restore it after use."""
    return await run(False, "clipboard", text)


# ---------------------------------------------------------------- Claude's own hidden Chrome
from chrome import Chrome  # noqa: E402

_chrome = Chrome()
_chrome_pool = ThreadPoolExecutor(max_workers=1)


def _mac_hide(pid):
    b = _state[True]
    b.my_pids.add(pid)
    end = time.time() + 4
    while time.time() < end:
        try:
            b._hide_now(pid)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.1)
    b._start_keeper()


def _point_button_at_chrome(text=""):
    """Tells the user's screen what Claude does in its Chrome: the card under the orange frame
    shows `text`, and «Показать, где Claude» opens this window."""
    try:
        import win32process
        import winbg
        for h in list(_state[True].my_wins):
            if win32process.GetWindowThreadProcessId(h)[1] == _chrome.pid:
                winbg.emit("status", hwnd=int(h), text=text or "Работаю в своём Chrome")
                return
    except Exception:  # noqa: BLE001
        pass


def _say_hidden(text):
    """A status line for the live viewer, when the user is watching."""
    try:
        b = _state.get(True)
        if b is not None and hasattr(b, "_say"):
            b._say(text)
    except Exception:  # noqa: BLE001
        pass


def _chrome_note(text):
    """Keeps a picture of Claude's Chrome with what it just did, for the replay."""
    if IS_MAC or not _chrome.pid:
        return
    def go():
        b = _state[True]
        for w in b.list_windows("Chrome"):
            if w.get("pid") == _chrome.pid and not w.get("minimized"):
                b._rec().record(w["hwnd"], "note", None, None, text, delay=0.5)
                return
    try:
        _pools[True].submit(go)
    except Exception:  # noqa: BLE001
        pass


STATUS_DOC = ("status = a short phrase in the user's language for the card under the orange frame "
              "around Claude's Chrome, saying what you do and why (e.g. «Проверяю, что кнопка "
              "расширения появилась»). The user watches it.")


async def chrome_run(fn, status=""):
    await run(True, "list_windows", "")      # the hidden world (desktop) exists before Chrome starts
    loop = asyncio.get_running_loop()
    if not OWN_ON_DESKTOP:
        mark_hidden_work()

    def go():
        if IS_MAC:
            on_start = lambda pid: _pools[True].submit(_mac_hide, pid).result()  # noqa: E731
        elif OWN_ON_DESKTOP:   # its window: a taskbar button behind the user's windows
            on_start = lambda pid: _pools[True].submit(lambda: _state[True].adopt(pid, wait=15)).result()  # noqa: E731
        else:
            on_start = None
        if OWN_ON_DESKTOP and not (_chrome.proc and _chrome.proc()):
            import winbg
            prev = winbg.guard_focus()
            try:
                started = _chrome.ensure("Default", on_start, minimized=True)
            finally:
                winbg.release_focus(prev, _state[True].my_wins)
        else:
            started = _chrome.ensure("Default" if OWN_ON_DESKTOP else HIDDEN_DESKTOP, on_start,
                                     minimized=OWN_ON_DESKTOP)
        if OWN_ON_DESKTOP and status:
            _point_button_at_chrome(status)     # the card says it while the step runs
        r = fn()
        if OWN_ON_DESKTOP:
            _point_button_at_chrome(status)
        return started, r
    return await loop.run_in_executor(_chrome_pool, go)


@mcp.tool()
async def chrome_open(url: str = "", extension: str = "", new_tab: bool = True, status: str = "") -> str:
    """Claude's OWN Chrome (own profile, never the user's Chrome; on Windows a taskbar button behind
    the user's windows that they can click to watch). Use it for any
    browser work you would otherwise hack around in code: testing a Chrome extension you are writing
    (extension = its folder with manifest.json; loaded unpacked, works in current Chrome where
    --load-extension no longer does), checking what a page really shows, reproducing a web bug.
    Opens url in a new tab (new_tab=False: navigate the current one). Then: chrome_eval, chrome_console,
    chrome_screenshot, chrome_reload after editing the extension. The window is also in
    list_windows(hidden=True, filter='Chrome') for ui_* tools. status = a short phrase in the user's language for the card under the orange frame
    around Claude's Chrome, saying what you do and why (e.g. «Проверяю, что кнопка расширения
    появилась»). The user watches it."""
    status = status or ("Открываю " + url.split("://")[-1][:60] if url else "Загружаю расширение")
    _say_hidden(status)
    started, r = await chrome_run(lambda: _chrome.open(url, extension, new_tab), status)
    if started:
        r["note"] = "Claude's Chrome started (hidden)"
    _chrome_note("Chrome: открываю " + (url or extension))
    return j(r)


@mcp.tool()
async def chrome_reload(reload_tabs: bool = True, status: str = "") -> str:
    """After editing extension files: reload every loaded extension and refresh the open tabs.
    status: what the card on Claude's Chrome says meanwhile."""
    r = j((await chrome_run(lambda: _chrome.reload(reload_tabs),
                            status or "Перезагружаю расширение после правки"))[1])
    _chrome_note("Chrome: перезагружаю расширение")
    return r


@mcp.tool()
async def chrome_eval(js: str, tab: str = "", status: str = "") -> str:
    """Run JavaScript in a tab of Claude's Chrome and get the value (promises awaited). tab: empty =
    the last opened tab, a part of the URL/title, a target id, or 'worker' = the extension's service
    worker (chrome.* APIs available there). Use it to click/type in pages (element.click(), set
    .value + dispatch 'input'), read the DOM, or check what a content script changed. status = a short phrase in the user's language for the card under the orange frame
    around Claude's Chrome, saying what you do and why (e.g. «Проверяю, что кнопка расширения
    появилась»). The user watches it."""
    what = status or "Проверяю страницу"
    _say_hidden(what)
    r = j((await chrome_run(lambda: _chrome.eval(js, tab), what))[1])
    _chrome_note(what)
    return r


@mcp.tool()
async def chrome_console(tab: str = "", errors_only: bool = False, clear: bool = True) -> str:
    """Console output and uncaught errors collected from every page, service worker and extension
    page of Claude's Chrome since the last call. tab filters by URL part or target type."""
    return j((await chrome_run(lambda: _chrome.console(tab, errors_only, clear),
                               "Читаю ошибки в консоли"))[1])


@mcp.tool()
async def chrome_tabs() -> str:
    """Pages, extension pages and service workers open in Claude's Chrome."""
    return j((await chrome_run(_chrome.tabs))[1])


@mcp.tool()
async def chrome_screenshot(tab: str = "", full_page: bool = False):
    """Picture of a tab of Claude's Chrome (an extension popup: open chrome-extension://<id>/popup.html
    as a tab first)."""
    png = (await chrome_run(lambda: _chrome.screenshot(tab, full_page), "Смотрю, как выглядит страница"))[1]
    return Image(data=png, format="png")


@mcp.tool()
async def chrome_close() -> str:
    """Close Claude's Chrome."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_chrome_pool, _chrome.close)


def _start_button():
    """Windows: the «Показать, где Claude» tray button (and Claude's cursor) is there from the start,
    so the user can always find it, whether Claude works in their windows or in hidden ones."""
    if IS_MAC or os.environ.get("GHOSTDESK_GHOST", "1") == "0":
        return
    try:
        import winbg
        winbg.start_ghost(wait=0)
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    import threading
    threading.Thread(target=_start_button, daemon=True).start()
    mcp.run()
