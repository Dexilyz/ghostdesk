"""macOS self-test (run on a GitHub macOS runner): launches TextEdit hidden, types into it through
Accessibility, reads it back, takes a window picture, checks the frontmost app never changed."""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server", "mac"))
import AppKit  # noqa: E402
import macbg  # noqa: E402

results = []


def check(name, ok, info=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({info})" if info else ""), flush=True)


ws = AppKit.NSWorkspace.sharedWorkspace()
front0 = ws.frontmostApplication().localizedName() if ws.frontmostApplication() else None
check("accessibility trusted", macbg.trusted(), "grant it to the python running this")

b = macbg.MacBG(macbg.HIDDEN_DESKTOP)
print(b.launch("TextEdit"))
win = None
for _ in range(40):
    # TextEdit opens a document window on start (or an Open panel on newer macOS)
    wins = b.list_windows("TextEdit")
    if wins:
        win = wins[0]["hwnd"]
        break
    time.sleep(0.5)
check("hidden TextEdit window found", win is not None, str(b.list_windows("TextEdit"))[:200])
app = [a for a in ws.runningApplications() if a.localizedName() == "TextEdit"]
check("TextEdit is hidden", app and app[0].isHidden())

if win:
    try:
        tree = b.tree(win, depth=8, max_nodes=80)
        print(tree[:1500])
        check("accessibility tree read", "[h" in tree)
        new = b.find(win, name="New Document")
        if new:
            print(b.click(new[0]["ref"]))
            time.sleep(1.5)
            win = b.list_windows("TextEdit")[0]["hwnd"]
        areas = b.find(win, type="AXTextArea")
        check("text area found", bool(areas))
        if areas:
            print(b.set_text(areas[0]["ref"], "hello from GhostDesk"))
            check("text set and read back", "hello from GhostDesk" in b.read_text(areas[0]["ref"]))
        png, scale, size = b.snapshot(win)
        with open(os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "textedit.png"), "wb") as f:
            f.write(png)
        check("window picture", len(png) > 2000, f"{len(png)} bytes, {size}")
    except Exception as e:  # noqa: BLE001
        check("no exceptions", False, repr(e))

front1 = ws.frontmostApplication().localizedName() if ws.frontmostApplication() else None
check("frontmost app unchanged", front0 == front1, f"{front0} -> {front1}")
for a in app:
    a.forceTerminate()
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
