---
name: ghostdesk
description: Use for ANY task that touches a desktop program or window on this computer - opening or using an app (Notepad, Excel, Word, a browser window, Explorer/Finder, Settings, Telegram, Discord, any installed program), reading what is in a window, clicking buttons, filling fields, saving files through an app, or "do it on my computer". Runs everything in the background with GhostDesk instead of computer-use or shell commands that open windows.
---

# GhostDesk: work in desktop apps without touching the user's screen

The user keeps using this computer while you work. Their mouse, keyboard, active window and screen
stay theirs. Nothing you do may pop up on their screen, not even for a moment.

## Rules
1. **Programs you need start hidden.** `launch(target, hidden=true)` (the default). This covers apps,
   files and URLs. Never open GUI programs from the shell: no `Start-Process`, `start`, `explorer`,
   `Invoke-Item`, `ii`, `open`, `open -a`, `xdg-open`, `notepad file.txt`. Command-line tools that
   print to stdout are fine in the shell.
2. **The user's own windows** (`hidden=false`) only when the task is about a window they already have
   open. Find it with `list_windows(filter)`. Never overwrite their unsaved text.
3. **No computer-use.** Do not take screenshots of the whole screen or move the real mouse. Look at a
   window with `window_snapshot`, even when it is covered or hidden.
4. **Never** `window_action(..., "focus")` unless the user asks to see the window.
5. Sending messages, posting, buying, deleting still need a clear yes from the user in chat.

## Flow
1. `launch("notepad", hidden=true)` or `list_windows("Telegram")`
2. `ui_find(window, name="Save", type="Button")` or `ui_tree(window, only_interactive=true)`
3. `ui_click(ref)`, `ui_set_text(ref, text)`, `ui_read(ref)` with the `[hN]` / `[eN]` refs
4. `window_snapshot(window)` to check the result
5. Canvas-only apps with no accessibility tree: `post_click(window, x, y)`, `post_text`, `post_keys`
   with coordinates read from `window_snapshot` (divide image pixels by the reported scale).
6. Close what you opened: `window_action(window, "close", hidden=true)`.

## Platform notes
- **Windows:** hidden programs live on a separate invisible desktop. Apps that keep one window per
  program (Notepad, browsers, Explorer) must be launched hidden, or they open inside the user's window.
  A minimized or tray-hidden window of the user's is opened behind their other windows automatically.
- **macOS:** hidden programs are started with `open -g -j` and kept hidden. Claude needs Accessibility
  and Screen Recording permission (System Settings > Privacy & Security). If tools say permission is
  missing, tell the user exactly which one to switch on; do not open Settings yourself.
- Games that read raw input (Fortnite, the Roblox client) ignore all of this. Do not act inside a game
  the user is playing.
