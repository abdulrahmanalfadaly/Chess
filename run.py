"""Start the loopback-only server, open the page, and stop once the page is closed.

This file starts with any Python 3.11+, so it can notice missing parts and have them installed.
"""
from pathlib import Path
import contextlib
import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from engine_config import BUNDLED_ENGINE

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
# Written when the libraries are installed, listing them. The setup file uses the same name.
READY = VENV / ".chess-lens-ready-2"
SETUP = ROOT / "Start Chess Lens.bat"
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
    import asyncio
    import uvicorn
    from websockets.protocol import State
    from app import app, presence

    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                presence.watch(self.stop)
                threading.Thread(target=open_page, daemon=True).start()

        def stop(self):
            self.should_exit = True

        async def shutdown(self, sockets=None):
            # uvicorn fails if it says goodbye to a page that is in the middle of leaving.
            def leaving():
                return [page for page in self.server_state.connections
                        if getattr(getattr(page, "conn", None), "state", None) in (State.CLOSING, State.CLOSED)]
            deadline = time.monotonic() + 1
            while leaving() and time.monotonic() < deadline:
                await asyncio.sleep(.02)
            for page in leaving():
                page.transport.abort()
                self.server_state.connections.discard(page)
            await super().shutdown(sockets=sockets)

    config = uvicorn.Config(app, log_level="warning", ws_max_size=MAX_FRAME_BYTES,
                            ws_per_message_deflate=False, timeout_graceful_shutdown=3)
    Server(config).run(sockets=[sock])


def missing():
    """Name the first part that has to be installed, or return None."""
    try:
        libraries = READY.read_text(encoding="utf-8").split()
    except OSError:
        libraries = []
    python = VENV / "Scripts" / "python.exe"
    if not libraries or not python.is_file() or not all((VENV/"Lib"/"site-packages"/name).exists() for name in libraries):
        return "libraries"
    if not Path(os.environ.get("STOCKFISH_PATH") or BUNDLED_ENGINE).is_file():
        return "chess engine"
    pieces = ROOT / "assets" / "pieces" / "neo"
    if not all((pieces / f"{color}{piece}.png").is_file() for color in "wb" for piece in "pnbrqk"):
        return "piece images"
    return None


def install(part, reason=""):
    """Open the setup window, which installs what is missing and then starts the app."""
    if "--installed" in sys.argv:  # Setup just ran; repeating it would never end.
        raise StartError(f"Chess Lens could not install its {part}. {reason}".strip())
    if part == "libraries":
        READY.unlink(missing_ok=True)
    os.startfile(SETUP, arguments="wait")


def launch():
    part = missing()
    if part:
        install(part)
    elif Path(sys.prefix).resolve() != VENV.resolve():
        # Continue with the Python that has the libraries.
        python = VENV / "Scripts" / ("pythonw.exe" if WINDOWLESS else "python.exe")
        process = subprocess.Popen([python, ROOT / "run.py", *sys.argv[1:]])
        if not WINDOWLESS:
            sys.exit(process.wait())
    else:
        try:
            import app, uvicorn  # noqa: F401
        except Exception as exc:  # A damaged library can fail in any way.
            install("libraries", f"{type(exc).__name__}: {exc}")
        else:
            main()


def main():
    from build_id import build_id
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
        launch()
    except StartError as exc:
        report(str(exc))
        sys.exit(1)
    except Exception as exc:
        import traceback
        if sys.stderr:
            traceback.print_exc()
        report(f"Chess Lens stopped unexpectedly: {exc}")
        sys.exit(1)
