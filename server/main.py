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
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
IS_MAC = sys.platform == "darwin"
sys.path.insert(0, os.path.join(HERE, "mac" if IS_MAC else "win"))

from mcp.server.fastmcp import FastMCP, Image  # noqa: E402

# import the backend on the main thread (Windows: COM init here must not touch worker threads)
if IS_MAC:
    from macbg import MacBG as Backend, HIDDEN_DESKTOP  # noqa: E402
else:
    from winbg import WinBG as Backend, HIDDEN_DESKTOP  # noqa: E402

_state = {}


def _init(key, desktop):
    def f():
        _state[key] = Backend(desktop)
    return f


# each world gets one thread that owns its accessibility object (and, on Windows, its desktop)
_pools = {
    False: ThreadPoolExecutor(max_workers=1, initializer=_init(False, None)),
    True: ThreadPoolExecutor(max_workers=1, initializer=_init(True, HIDDEN_DESKTOP)),
}


async def run(hidden, fn_name, *a, **kw):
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
    """Start a program, file or URL. ALWAYS keep hidden=True (default): it runs invisibly and the user
    never sees it. target = exe path or name on PATH (Windows), app name or path (macOS), or a file /
    URL. hidden=False starts it on the user's screen without focus - only when the user asked for that."""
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


if __name__ == "__main__":
    mcp.run()
