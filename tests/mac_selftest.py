"""macOS self-test (run on a GitHub macOS runner): launches TextEdit hidden, types into it through
Accessibility, reads it back, takes a window picture, checks the frontmost app never changed."""
import os
import subprocess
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


def front():
    # NSWorkspace is stale outside a Cocoa run loop; ask System Events instead
    return subprocess.run(["osascript", "-e", "tell application \"System Events\" to get name of first process whose frontmost is true"],
                          capture_output=True, text=True).stdout.strip()


front0 = front()
check("accessibility trusted", macbg.trusted(), "grant it to the python running this")

b = macbg.MacBG(macbg.HIDDEN_DESKTOP)
print(b.launch("TextEdit"))
win = None
for _ in range(40):
    # TextEdit opens a document window on start (or an Open panel on newer macOS)
    wins = b.list_windows()  # hidden world: only programs this backend launched
    if wins:
        win = wins[0]["hwnd"]
        break
    time.sleep(0.5)
check("hidden TextEdit window found", win is not None, str(b.list_windows("TextEdit"))[:200])
pid = b.list_windows()[0]["pid"] if win else None
app = [AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)] if pid else []
time.sleep(1.5)
shown = [w["title"] for w in b._windows() if w["pid"] == pid and w["on_screen"]]
check("no window of the hidden copy is on screen", not shown, str(shown))
check("TextEdit is our own hidden copy", app and app[0].isHidden() and pid in b.my_pids, f"pid {pid}")

if win:
    try:
        tree = b.tree(win, depth=8, max_nodes=80)
        print(tree[:1500])
        check("accessibility tree read", "[h" in tree)
        new = b.find(win, name="New Document")
        if new:
            print(b.click(new[0]["ref"]))
            time.sleep(1.5)
            win = b.list_windows()[0]["hwnd"]
        areas = b.find(win, type="AXTextArea")
        check("text area found", bool(areas))
        if areas:
            print(b.set_text(areas[0]["ref"], "hello from GhostDesk"))
            check("text set and read back", "hello from GhostDesk" in b.read_text(areas[0]["ref"]))
        png, scale, size = b.snapshot(win)
        with open(os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "textedit.png"), "wb") as f:
            f.write(png)
        import io
        from PIL import Image
        g = Image.open(io.BytesIO(png)).convert("L")
        lit = sum(1 for v in g.getdata() if v > 12) / (g.width * g.height)
        check("window picture shows the window", lit > 0.5, f"{lit:.0%} not black, {size}")
    except Exception as e:  # noqa: BLE001
        check("no exceptions", False, repr(e))

front1 = front()
check("frontmost app unchanged", front0 == front1, f"{front0} -> {front1}")
for a in app:
    a.forceTerminate()
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
