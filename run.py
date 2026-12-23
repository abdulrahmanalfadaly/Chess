"""Start the loopback-only server, open the page, and stop once the page is closed."""
from pathlib import Path
import contextlib
import ctypes
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
PORT = 8765
# Uncompressed frames stay on this PC, where compressing them only adds delay.
MAX_FRAME_BYTES = 40_000_000
START_SECONDS = 20
# pythonw.exe has no console, so there is nowhere to print.
WINDOWLESS = sys.stderr is None or Path(sys.executable).stem.lower() == "pythonw"


class StartError(Exception):
    """A problem to explain to the user in plain words."""


def request(path, method="GET"):
    call = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method=method, headers={"X-Chess-Lens": "1"})
    with urllib.request.urlopen(call, timeout=2) as response:
        return response.read()


def claim_port():
    """Hold the port from here on, so two quick launches cannot both start a server."""
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", PORT))
        return sock
    except OSError:
        sock.close()
        return None


def open_page():
    webbrowser.open(f"http://127.0.0.1:{PORT}")


def running_build():
    """Return the build of the server on this port, or None while it is not answering."""
    try:
        health = json.loads(request("/api/health"))
        if health["app"] == "chess-lens":
            return health.get("build", "")
    except (urllib.error.HTTPError, ValueError, KeyError, TypeError):
        pass
    except OSError:
        return None
    raise StartError(f"Port {PORT} is being used by another program. Close it, then open Chess Lens again.")


def start(build):
    """Take the port, replacing an older Chess Lens. Return None if this build already runs."""
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        sock = claim_port()
        if sock:
            return sock
        running = running_build()
        if running == build:
            return None
        if running is not None:
            try:
                request("/api/shutdown", "POST")
            except urllib.error.HTTPError as exc:
                raise StartError("An older Chess Lens is still running. Close its black window, "
                                 "then open Chess Lens again.") from exc
            except OSError:
                pass  # It closed before answering.
        time.sleep(.25)
    raise StartError(f"Chess Lens could not start because port {PORT} is busy. Try again in a minute.")


def serve(sock):
    import uvicorn
    from app import app, presence

    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                presence.watch(self.stop)
                threading.Thread(target=open_page, daemon=True).start()

        def stop(self):
            self.should_exit = True

    config = uvicorn.Config(app, log_level="warning", ws_max_size=MAX_FRAME_BYTES,
                            ws_per_message_deflate=False, timeout_graceful_shutdown=3)
    Server(config).run(sockets=[sock])


def main():
    from build_id import build_id
    from engine_service import engine_path
    engine = engine_path()
    if not engine or not engine.is_file() or len(list((ROOT/"assets"/"pieces"/"neo").glob("*.png"))) != 12:
        raise StartError("Setup is not finished. Open Start Chess Lens.bat in the Chess Lens folder.")
    sock = start(build_id())
    if sock is None:
        open_page()
        return
    if WINDOWLESS:
        sys.stdout = sys.stderr = open(ROOT/"chess-lens.log", "w", encoding="utf-8", buffering=1)
    else:
        print(f"Chess Lens: http://127.0.0.1:{PORT}\nIt stops by itself after you close the page.")
    with contextlib.closing(sock):
        serve(sock)


def report(message):
    if WINDOWLESS and os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, message, "Chess Lens", 0x10 | 0x10000)
    else:
        print(message, file=sys.stderr)


if __name__ == "__main__":
    os.chdir(ROOT)
    try:
        main()
    except StartError as exc:
        report(str(exc))
        sys.exit(1)
    except ImportError as exc:
        report(f"Setup is not finished ({exc}). Open Start Chess Lens.bat in the Chess Lens folder.")
        sys.exit(1)
    except Exception as exc:
        import traceback
        if sys.stderr:
            traceback.print_exc()
        report(f"Chess Lens stopped unexpectedly: {exc}")
        sys.exit(1)
