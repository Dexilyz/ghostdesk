---
name: ghostdesk
description: Use for ANY task that touches a desktop program, a window or a browser on this computer - opening or using an app (Notepad, Excel, Word, Explorer/Finder, Settings, Telegram, Discord, any installed program), reading what is in a window, clicking buttons, filling fields, saving files through an app, "do it on my computer", AND browser work - developing, loading, testing or debugging a Chrome extension, checking how a web page looks or behaves, reading its console errors, filling a web form. Runs everything in the background with GhostDesk (its own Chrome for browser work) instead of computer-use, headless/puppeteer scripts or shell commands that open windows; the user can click Claude's taskbar button and watch.
---

# GhostDesk: work in desktop apps without touching the user's screen

The user keeps using this computer while you work. Their mouse, keyboard and active window stay
theirs: nothing you open may jump over their windows or take the focus. But nothing is hidden from
them either: on Windows every program you start is a button on their taskbar, behind their windows,
and they click it whenever they want to watch you work.

## Rules
1. **Programs you need are Claude's own windows.** `launch(target, hidden=true)` (the default) opens
   them behind the user's windows with a taskbar button. This covers apps and files; web pages go to
   `chrome_open`. Never open GUI programs from the shell: no `Start-Process`, `start`, `explorer`,
   `Invoke-Item`, `ii`, `open`, `open -a`, `xdg-open`, `notepad file.txt`. Command-line tools that
   print to stdout are fine in the shell.
2. **The user's own windows** (`hidden=false`) only when the task is about a window they already have
   open. Find it with `list_windows(filter)`. Never overwrite their unsaved text.
3. **No computer-use.** Do not take screenshots of the whole screen or move the real mouse. Look at a
   window with `window_snapshot`, even when it is covered or hidden.
4. **Never** `window_action(..., "focus")` unless the user asks to see the window.
5. Sending messages, posting, buying, deleting still need a clear yes from the user in chat.

## When to use it (use it more, not less)
- Any program or window is involved: GhostDesk, not a script that edits the app's files behind its back.
- **Any browser task: Claude's own Chrome.** It has its own profile, so it never touches the
  user's Chrome, and it loads unpacked extensions (plain `--load-extension` no longer works in Chrome).
  - Chrome extension work: `chrome_open("https://site.to.test", extension="C:/path/to/ext")`, then
    after every edit `chrome_reload()` and `chrome_console(errors_only=true)`. Check the result with
    `chrome_eval("document.querySelector(...)...")` or `chrome_screenshot()`. Popup or options page:
    `chrome_open("chrome-extension://<id>/popup.html")`. Service worker: `chrome_eval(js, tab="worker")`.
  - Pages: `chrome_open(url)`, then `chrome_eval` to read the DOM, click (`el.click()`), or fill fields
    (set `.value` and dispatch an `input` event).
  - Never: puppeteer/playwright/selenium scripts, `chrome --headless` from the shell, asking the user
    to reload the extension and copy errors for you.
- The user wants to be able to watch. Their tray button «Показать, где Claude» opens the window Claude
  works in, or a live view of Claude's hidden programs, including its Chrome. On macOS they can click
  the hidden app in the Dock. So do the work where it can be watched, not in an invisible script.

## Flow
1. `launch("notepad", hidden=true)` or `list_windows("Telegram")`
2. `ui_find(window, name="Save", type="Button")` or `ui_tree(window, only_interactive=true)`
3. `ui_click(ref)`, `ui_set_text(ref, text)`, `ui_read(ref)` with the `[hN]` / `[eN]` refs
4. `window_snapshot(window)` to check the result
5. Canvas-only apps with no accessibility tree: `post_click(window, x, y)`, `post_text`, `post_keys`
   with coordinates read from `window_snapshot` (divide image pixels by the reported scale).
6. Close what you opened: `window_action(window, "close", hidden=true)`.

## Platform notes
- **Windows:** Claude's programs open on the user's desktop behind their windows, never focused (if one
  grabs the focus by itself, it is handed straight back). Notepad and Windows Terminal would open as a
  tab inside the user's window when the user has one open: launch refuses then; write the file directly.
  `GHOSTDESK_HIDDEN_DESKTOP=1` brings back the old invisible desktop.
  A minimized or tray-hidden window of the user's is opened behind their other windows automatically.
- **macOS:** hidden programs are started with `open -g -j` and kept hidden. Claude needs Accessibility
  and Screen Recording permission (System Settings > Privacy & Security). If tools say permission is
  missing, tell the user exactly which one to switch on; do not open Settings yourself.
- Games that read raw input (Fortnite, the Roblox client) ignore all of this. Do not act inside a game
  the user is playing.
