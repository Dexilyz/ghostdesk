"""GhostDesk launcher: needs only a stock Python 3.10+.

Normal start: runs server/main.py from GhostDesk's own venv, stdio passed straight through.
First start (or after an update changes the requirements): Claude gives a server only ~30 s to
answer, and installing the packages takes longer. So the launcher answers `initialize` itself at
once, installs in the background (quietly, no console window), then starts the real server, replays
the handshake to it and relays everything both ways. Requests that arrive meanwhile wait in a queue.
Nothing but MCP messages is ever written to stdout."""
import hashlib
import json
import os
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
NO_WINDOW = 0x08000000 if IS_WIN else 0  # CREATE_NO_WINDOW


def data_dir():
    d = os.environ.get("CLAUDE_PLUGIN_DATA") or os.environ.get("GHOSTDESK_DATA")
    if not d:
        if IS_WIN:
            d = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "GhostDesk")
        elif IS_MAC:
            d = os.path.expanduser("~/Library/Application Support/GhostDesk")
        else:
            d = os.path.expanduser("~/.local/share/ghostdesk")
    os.makedirs(d, exist_ok=True)
    return d


def requirements():
    name = "requirements-win.txt" if IS_WIN else "requirements-mac.txt" if IS_MAC else None
    if not name:
        sys.exit("GhostDesk supports Windows and macOS only")
    path = os.path.join(HERE, name)
    with open(path, "rb") as f:
        return path, hashlib.sha1(f.read() + sys.version.encode()).hexdigest()


def paths():
    d = data_dir()
    vdir = os.path.join(d, "venv")
    py = os.path.join(vdir, "Scripts", "python.exe") if IS_WIN else os.path.join(vdir, "bin", "python")
    return d, vdir, py, os.path.join(vdir, ".ghostdesk-req")


def env_ready():
    _, _, py, stamp = paths()
    try:
        with open(stamp) as f:
            return os.path.exists(py) and f.read() == requirements()[1]
    except OSError:
        return False


def install():
    d, vdir, py, stamp = paths()
    req, digest = requirements()
    with open(os.path.join(d, "install.log"), "a", encoding="utf-8") as log:
        if not os.path.exists(py):
            subprocess.run([sys.executable, "-m", "venv", "--clear", vdir], stdout=log, stderr=log,
                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, check=True)
        subprocess.run([py, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "-q",
                        "-r", req], stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                       creationflags=NO_WINDOW, check=True)
    with open(stamp, "w") as f:
        f.write(digest)


def server_cmd():
    return [paths()[2], os.path.join(HERE, "main.py")] + sys.argv[1:]


def server_env():
    return dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")


def run_direct():
    r = subprocess.run(server_cmd(), env=server_env(), creationflags=NO_WINDOW,
                       stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr)
    sys.exit(r.returncode)


# ------------------------------------------------------------------ first start: answering proxy
def run_proxy():
    out = sys.stdout.buffer
    out_lock = threading.Lock()
    mu = threading.Lock()                 # guards child / queue / failed
    st = {"init": None, "child": None, "failed": None, "queue": []}

    def send(obj):
        with out_lock:
            out.write((json.dumps(obj) + "\n").encode())
            out.flush()

    def fail(msg):
        if "id" in msg and "method" in msg:
            send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32603, "message": st["failed"]}})

    def start_child():
        child = subprocess.Popen(server_cmd(), env=server_env(), creationflags=NO_WINDOW,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr)
        # replay the handshake; the child's answer is swallowed (Claude already has ours)
        child.stdin.write((json.dumps(st["init"]) + "\n").encode())
        child.stdin.flush()
        child.stdout.readline()
        child.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        child.stdin.flush()

        def pump():
            for line in child.stdout:
                with out_lock:
                    out.write(line)
                    out.flush()
            os._exit(child.wait() or 0)
        threading.Thread(target=pump, daemon=True).start()
        return child

    def installer():
        try:
            install()
            child = start_child()
        except Exception as e:  # noqa: BLE001
            with mu:
                st["failed"] = (f"GhostDesk could not install its packages ({e}); "
                                f"see {os.path.join(paths()[0], 'install.log')}")
                for m in st["queue"]:
                    fail(m)
                st["queue"].clear()
            return
        with mu:
            for m in st["queue"]:
                if m.get("method") != "notifications/initialized":
                    child.stdin.write((json.dumps(m) + "\n").encode())
            child.stdin.flush()
            st["queue"].clear()
            st["child"] = child

    for raw in sys.stdin.buffer:
        if not raw.strip():
            continue
        with mu:
            child = st["child"]
            if child is not None:
                child.stdin.write(raw)
                child.stdin.flush()
                continue
            msg = json.loads(raw)
            if msg.get("method") == "initialize" and st["init"] is None:
                st["init"] = msg
                with open(os.path.join(HERE, "instructions.txt"), encoding="utf-8") as f:
                    instructions = f.read()
                send({"jsonrpc": "2.0", "id": msg["id"], "result": {
                    "protocolVersion": msg.get("params", {}).get("protocolVersion", "2025-06-18"),
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "ghostdesk", "version": "0.1.0"},
                    "instructions": instructions}})
                threading.Thread(target=installer, daemon=True).start()
            elif msg.get("method") == "ping" and "id" in msg:
                send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
            elif msg.get("method") == "tools/list" and "id" in msg and not st["failed"]:
                # answer from the saved list; calls wait in the queue until the server is up
                with open(os.path.join(HERE, "tools.json"), encoding="utf-8") as f:
                    send({"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": json.load(f)}})
            elif st["failed"]:
                fail(msg)
            else:
                st["queue"].append(msg)   # still installing
    with mu:
        child = st["child"]
    if child is not None:
        child.stdin.close()
        child.wait()


def main():
    if sys.version_info < (3, 10):
        sys.exit("GhostDesk needs Python 3.10 or newer")
    if env_ready():
        run_direct()
    else:
        run_proxy()


if __name__ == "__main__":
    main()
