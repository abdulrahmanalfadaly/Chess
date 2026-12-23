"""Launch a loopback-only server and open the default browser after it is ready."""
from pathlib import Path
import socket
import threading
import time
import urllib.request
import webbrowser
import uvicorn

PORT = 8765
# Uncompressed frames stay on this PC, where compressing them only adds delay.
MAX_FRAME_BYTES = 40_000_000
URL = f"http://127.0.0.1:{PORT}"


def open_when_ready():
    for _ in range(60):
        try:
            with urllib.request.urlopen(f"{URL}/api/health", timeout=1) as response:
                if b'"app":"chess-lens"' in response.read():
                    webbrowser.open(URL)
                    return
        except OSError:
            time.sleep(0.5)


if __name__ == "__main__":
    import os
    os.chdir(Path(__file__).resolve().parent)
    with socket.socket() as sock:
        busy = sock.connect_ex(("127.0.0.1", PORT)) == 0
    if busy:
        try:
            with urllib.request.urlopen(f"{URL}/api/health", timeout=2) as response:
                if b'"app":"chess-lens"' not in response.read():
                    raise RuntimeError(f"Port {PORT} is being used by another program.")
            webbrowser.open(URL)
        except OSError as exc:
            raise RuntimeError(f"Port {PORT} is unavailable. Close the other program first.") from exc
    else:
        print(f"Chess Lens: {URL}\nClose this window to stop the server.")
        threading.Thread(target=open_when_ready, daemon=True).start()
        uvicorn.run("app:app", host="127.0.0.1", port=PORT, log_level="warning",
                    ws_max_size=MAX_FRAME_BYTES, ws_per_message_deflate=False)

