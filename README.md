# GhostDesk

**Everything in the background.** · **Всё — в фоне.**

**Videos:** [Windows](docs/ghostdesk-windows.mp4) · [macOS](docs/ghostdesk-mac.mp4) - filmed on real machines by `.github/workflows/demo-win.yml` and `demo.yml`.

Claude works in your desktop apps **in the background**, on Windows and macOS. You keep using the same computer: your mouse, keyboard, active window and screen stay yours.

- Programs Claude needs open as **Claude's own windows**. On Windows: a taskbar button behind the user's windows, never focused, so the user can click it to watch (`GHOSTDESK_HIDDEN_DESKTOP=1` for the old invisible desktop). On macOS they start hidden (`open -g -j`) and can be brought up from the Dock.
- In your own open windows, Claude works through the accessibility interface (UI Automation on Windows, AX on macOS) instead of your mouse. Its own orange cursor shows only above the window it works in.
- On Windows, the **«Показать, где Claude»** taskbar button shows where Claude is working. When Claude is idle, the button replays what it did.
- With the plugin installed, Claude **always** uses GhostDesk:
  - Its server instructions and skill tell Claude to launch every program hidden and never to open windows through the shell.
  - A hook refuses computer-use (full-screen screenshots and real mouse clicks).

## Install

Requires Python 3.10 or newer: `python` on Windows, `python3` on macOS. On first start, GhostDesk installs its own packages into a private folder, quietly and without a console window. This takes about a minute. Claude can see the tools right away; the first call waits until the install is done.

**Claude Code (CLI or the Code tab of the desktop app):**
```
claude plugin marketplace add Dexilyz/ghostdesk
claude plugin install ghostdesk@ghostdesk
```

**Claude Desktop (chat):** download `ghostdesk.mcpb` and double-click it, or use Settings > Extensions > Install Extension.

**macOS permissions:** give Claude *Accessibility* and *Screen Recording* in System Settings > Privacy & Security.

## Tools
`list_windows`, `launch` (hidden by default), `ui_tree`, `ui_find`, `ui_click`, `ui_set_text`, `ui_read`, `ui_scroll`, `ui_set_range`, `ui_wait_for`, `window_snapshot`, `window_action`, `post_click`, `post_wheel`, `post_text`, `post_keys`, `clipboard`.

Browser: `chrome_open`, `chrome_reload`, `chrome_eval`, `chrome_console`, `chrome_tabs`, `chrome_screenshot`, `chrome_close` drive Claude's own Chrome (own profile, never the user's) over the DevTools pipe. `chrome_open(url, extension=<folder>)` loads an unpacked extension with `Extensions.loadUnpacked`, which still works now that Chrome ignores `--load-extension`. Console output of pages, service workers and extension pages is collected live.

Status card: on the window Claude works in, a card at the top-left says what Claude is doing, with the Claude Code thinking glyphs. Your own picture instead: `spinner.png` in GhostDesk's data folder (kept across updates) or `GHOSTDESK_SPINNER_IMAGE=<path>`; a black-on-transparent picture is painted orange.

Watching: the tray button «Показать, где Claude» opens the user's window Claude works in, or, while Claude works in its hidden programs (including its Chrome), the live view of them. On macOS a hidden program the user brings forward from the Dock stays visible while they watch.

## Limits
- Games that read raw input (DirectX/Vulkan or Metal) ignore background input.
- Some apps allow only one copy (Telegram, for example). Those can be used only through your own window, which still works without your mouse or focus.
- On macOS, the replay button is not available yet.

## Layout
- `server/launcher.py`: the first-start installer and the server's start. It uses only the standard library.
- `server/main.py`: the MCP server, shared by both platforms.
- `server/win/`: the Windows backend:
  - `winbg.py`: the core
  - `ghost.py`: the cursor
  - `tray.py`: the button
  - `replay.py`: the replay
- `server/mac/`: the macOS backend:
  - `macbg.py`: the core
  - `ghost_mac.py`: the cursor
- `.claude-plugin/`, `skills/`, `hooks/`: the Claude Code plugin.
- `manifest.json`: the desktop extension (`npx @anthropic-ai/mcpb pack . ghostdesk.mcpb`).
- After changing the tools, run `tools/dump_tools.py` to regenerate `server/tools.json`.
- Tests:
  - `server/win/selftest.py`, `server/win/replaytest.py`: these run on the hidden desktop only.
  - `tests/mac_selftest.py`: runs on GitHub's macOS runner (`.github/workflows/test.yml`).
