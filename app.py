from pathlib import Path
import asyncio
import contextlib
import json
import struct
import threading
import time
from urllib.parse import urlparse
import cv2
import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.concurrency import run_in_threadpool
from vision import Recognizer, detect_board, grid_score, is_floating_board, split_cells, placement, detect_orientation, highlighted_move
from tracking import PositionTracker
from engine_config import DEPTH_LEVELS
from engine_service import Engine, engine_path
from screen_arrow import ScreenArrow, window_handle

ROOT = Path(__file__).resolve().parent
# Uncompressed frame from static/screen-frames.js: magic, frame width and height, then
# the x, y, width, and height of the included part, padding, and its BGRX pixels.
RAW_MAGIC = b"CLF1"
RAW_HEADER = struct.Struct("<4s7I")
app = FastAPI(docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
app.mount("/static", StaticFiles(directory=ROOT/"static"), name="static")
app.mount("/pieces", StaticFiles(directory=ROOT/"assets"/"pieces", check_dir=False), name="pieces")


@app.get("/")
def index():
    return FileResponse(ROOT/"static"/"index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/health")
def health():
    path = engine_path()
    return {"app": "chess-lens", "version": 2, "engine": bool(path and path.is_file()),
            "pieces": len(list((ROOT/"assets"/"pieces"/"neo").glob("*.png"))) == 12}


class Session:
    def __init__(self, notify=None):
        self.recognizer = Recognizer(ROOT)
        self.tracker = PositionTracker()
        self.notify = notify
        self.rect = None
        self.orientation = None
        self.dimensions = None
        self.last_scan = 0
        self.uncertain_since = None
        self.ready = False
        self.arrow = ScreenArrow()
        self.window = None
        self._arrow_lock = threading.Lock()
        self.engine = Engine(self._engine_updated)

    def _engine_updated(self):
        # Runs on the engine thread: the arrow never waits for the network or the page.
        self.sync_arrow()
        if self.notify:
            self.notify()

    def set_source(self, label, enabled):
        """Choose the shared window to draw on; other kinds of source have none."""
        self.window = window_handle(label) if enabled else None
        self.sync_arrow()

    def sync_arrow(self):
        # Capture and analysis run on different threads. Re-reading the state under
        # the lock means the last caller always leaves the current move on screen.
        with self._arrow_lock:
            snapshot = self.engine.snapshot()
            lines = snapshot.get("lines") if snapshot else None
            if self.window and self.ready and self.rect and lines:
                self.arrow.show(self.window, self.dimensions, self.rect,
                                lines[0]["from"], lines[0]["to"], self.orientation)
            else:
                self.arrow.hide()

    def close(self):
        self.arrow.close()
        self.engine.close()

    def _waiting(self, status, message, **extra):
        self.ready = False
        position_id = self.engine.set_position(None)
        return {"status": status, "message": message, "rect": self.rect,
                "position_id": position_id, **extra}

    def pause(self):
        self.rect = None
        self.last_scan = 0
        return self._waiting("paused", "Waiting for the shared window…")

    def frame(self, payload):
        """Read one captured frame: board pixels, a whole raw frame, or an encoded image."""
        if payload[:4] == RAW_MAGIC:
            return self._raw_frame(payload)
        if len(payload) > 8_000_000:
            raise ValueError("Captured frame is too large.")
        image = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
        if image is None or max(image.shape[:2]) > 4096:
            raise ValueError("Invalid captured image.")
        return self._read(image, image.shape[:2])

    def _raw_frame(self, payload):
        if len(payload) < RAW_HEADER.size:
            raise ValueError("Invalid captured image.")
        _, frame_width, frame_height, x, y, width, height, _ = RAW_HEADER.unpack_from(payload)
        if (not width or not height or max(frame_width, frame_height) > 8192 or x+width > frame_width
                or y+height > frame_height or len(payload) != RAW_HEADER.size + width*height*4):
            raise ValueError("Invalid captured image.")
        pixels = np.frombuffer(payload, np.uint8, offset=RAW_HEADER.size).reshape(height, width, 4)
        image = cv2.cvtColor(pixels, cv2.COLOR_BGRA2BGR)
        return self._read(image, (frame_height, frame_width), (x, y), time.monotonic())

    def _read(self, image, dimensions, offset=(0, 0), at=None):
        """image is the part of the frame at offset; self.rect always uses whole-frame pixels."""
        started = time.perf_counter()
        cropped = image.shape[:2] != dimensions
        if self.dimensions and dimensions != self.dimensions:
            self.rect = None
            self.last_scan = 0
        self.dimensions = dimensions
        local = self.rect and (self.rect[0]-offset[0], self.rect[1]-offset[1], self.rect[2])
        # grid_score also rejects a board that is not entirely inside this image.
        if local and (grid_score(image, local) < .80 or is_floating_board(image, local)):
            self.rect = None
            if cropped:
                self.last_scan = 0
        if not self.rect and not cropped and time.monotonic()-self.last_scan >= .4:
            self.last_scan = time.monotonic()
            self.rect = local = detect_board(image)
        if not self.rect:
            return self._waiting("searching", "Looking for your chessboard…")
        cells = split_cells(image, local)
        symbols, confidence, uncertain = self.recognizer.read(cells)
        orientation = detect_orientation(image, local, cells, symbols, self.orientation)
        if orientation is None:
            return self._waiting("searching", "Reading the board coordinates…")
        self.orientation = orientation
        observed = placement(symbols, orientation)
        base = {"confidence": round(confidence*100), "orientation": orientation, "observed": observed}
        if uncertain:
            # A tab/window resize can shift the board a few pixels while its
            # old crop still looks like a checkerboard. Do not reuse that crop
            # forever when the pieces no longer line up with it. Live frames also
            # catch pieces in motion, so give those a moment before searching again.
            self.uncertain_since = self.uncertain_since or at
            if at is None or at-self.uncertain_since > .25:
                self.rect = self.uncertain_since = None
                self.last_scan = 0
            return self._waiting("settling", "Waiting for the pieces to settle…", **base)
        self.uncertain_since = None
        turn_hint, last_move = highlighted_move(image, local, symbols, orientation)
        status, message = self.tracker.observe(observed, turn_hint, last_move, at)
        if status != "ready":
            return self._waiting(status, message, **base)
        board = self.tracker.board
        position_id = self.engine.set_position(board)
        self.ready = True
        return {**base, "status": "ready", "message": message, "rect": self.rect,
                "fen": board.fen(), "turn": "white" if board.turn else "black",
                "turn_source": self.tracker.turn_source, "position_id": position_id,
                "latency_ms": round((time.perf_counter()-started)*1000)}


@app.websocket("/ws")
async def capture(websocket: WebSocket):
    origin = urlparse(websocket.headers.get("origin", ""))
    if origin.scheme not in ("http", "https") or origin.netloc != websocket.headers.get("host") or origin.hostname not in ("localhost", "127.0.0.1", "testserver"):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    session = None
    publisher = None
    send_lock = asyncio.Lock()
    updated = asyncio.Event()
    loop = asyncio.get_running_loop()

    def notify():
        with contextlib.suppress(RuntimeError):  # The server is shutting down.
            loop.call_soon_threadsafe(updated.set)

    async def send(data):
        async with send_lock:
            await websocket.send_json(data)

    async def publish_analysis():
        last_sequence = -1
        while True:
            await updated.wait()
            updated.clear()
            snapshot = session.engine.snapshot()
            if snapshot and session.ready and snapshot["sequence"] != last_sequence:
                await send(snapshot)
                last_sequence = snapshot["sequence"]
            # The first lines arrive in a burst; the page only needs the newest.
            await asyncio.sleep(.02)

    try:
        session = await run_in_threadpool(Session, notify)
        publisher = asyncio.create_task(publish_analysis())
        while True:
            event = await websocket.receive()
            if event["type"] == "websocket.disconnect":
                break
            if event.get("text"):
                try:
                    control = json.loads(event["text"])
                except (ValueError, TypeError):
                    continue
                if isinstance(control, dict) and control.get("type") == "pause":
                    result = await run_in_threadpool(session.pause)
                    session.sync_arrow()
                    await send({"type": "paused", **result})
                elif isinstance(control, dict) and control.get("type") == "source":
                    session.set_source(control.get("label"), control.get("arrow") is True)
                elif isinstance(control, dict) and control.get("type") == "depth":
                    level = control.get("level")
                    if isinstance(level, str) and level in DEPTH_LEVELS:
                        session.engine.set_depth(DEPTH_LEVELS[level])
            if event.get("bytes"):
                try:
                    result = await run_in_threadpool(session.frame, event["bytes"])
                    session.sync_arrow()
                    await send({"type": "frame", **result})
                    updated.set()
                except (ValueError, RuntimeError, cv2.error) as exc:
                    session.ready = False
                    session.engine.set_position(None)
                    session.sync_arrow()
                    await send({"type": "error", "message": str(exc)})
    except WebSocketDisconnect:
        pass
    except Exception:
        import logging
        logging.exception("Capture session failed")
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await send({"type": "error", "message": "Connection interrupted. Share the screen again."})
    finally:
        # Submit this before awaiting anything: an abrupt disconnect can cancel this
        # task, and the engine and arrow must still be released.
        closing = loop.run_in_executor(None, session.close) if session else None
        if publisher:
            publisher.cancel()
            with contextlib.suppress(asyncio.CancelledError, RuntimeError, WebSocketDisconnect):
                await publisher
        if closing:
            await closing
