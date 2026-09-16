from pathlib import Path
import asyncio
import contextlib
import json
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
from engine_service import Engine, engine_path

ROOT = Path(__file__).resolve().parent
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
    def __init__(self):
        self.recognizer = Recognizer(ROOT)
        self.tracker = PositionTracker()
        self.engine = Engine()
        self.rect = None
        self.orientation = None
        self.dimensions = None
        self.last_scan = 0
        self.ready = False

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
        started = time.perf_counter()
        if len(payload) > 8_000_000:
            raise ValueError("Captured frame is too large.")
        image = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
        if image is None or max(image.shape[:2]) > 4096:
            raise ValueError("Invalid captured image.")
        dimensions = image.shape[:2]
        if self.dimensions and dimensions != self.dimensions:
            self.rect = None
            self.last_scan = 0
        self.dimensions = dimensions
        if self.rect and (grid_score(image, self.rect) < .80 or is_floating_board(image, self.rect)):
            self.rect = None
        if not self.rect and time.monotonic()-self.last_scan >= .4:
            self.last_scan = time.monotonic()
            self.rect = detect_board(image)
        if not self.rect:
            return self._waiting("searching", "Looking for your chessboard…")
        cells = split_cells(image, self.rect)
        symbols, confidence, uncertain = self.recognizer.read(cells)
        orientation = detect_orientation(image, self.rect, cells, symbols, self.orientation)
        if orientation is None:
            return self._waiting("searching", "Reading the board coordinates…")
        self.orientation = orientation
        observed = placement(symbols, orientation)
        base = {"confidence": round(confidence*100), "orientation": orientation, "observed": observed}
        if uncertain:
            # A tab/window resize can shift the board a few pixels while its
            # old crop still looks like a checkerboard. Do not reuse that crop
            # forever when the pieces no longer line up with it.
            self.rect = None
            self.last_scan = 0
            return self._waiting("settling", "Waiting for the pieces to settle…", **base)
        turn_hint, last_move = highlighted_move(image, self.rect, symbols, orientation)
        status, message = self.tracker.observe(observed, turn_hint, last_move)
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

    async def send(data):
        async with send_lock:
            await websocket.send_json(data)

    async def publish_analysis():
        last_sequence = -1
        while True:
            snapshot = session.engine.snapshot()
            if snapshot and session.ready and snapshot["sequence"] != last_sequence:
                await send(snapshot)
                last_sequence = snapshot["sequence"]
            await asyncio.sleep(.04)

    try:
        session = await run_in_threadpool(Session)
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
                    await send({"type": "paused", **result})
            if event.get("bytes"):
                try:
                    result = await run_in_threadpool(session.frame, event["bytes"])
                    await send({"type": "frame", **result})
                except (ValueError, RuntimeError, cv2.error) as exc:
                    session.ready = False
                    session.engine.set_position(None)
                    await send({"type": "error", "message": str(exc)})
    except WebSocketDisconnect:
        pass
    except Exception:
        import logging
        logging.exception("Capture session failed")
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await send({"type": "error", "message": "Connection interrupted. Share the screen again."})
    finally:
        if publisher:
            publisher.cancel()
            with contextlib.suppress(asyncio.CancelledError, RuntimeError, WebSocketDisconnect):
                await publisher
        if session:
            await run_in_threadpool(session.engine.close)
