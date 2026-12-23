"""One persistent, interruptible Stockfish search per captured board."""
from pathlib import Path
import os
import subprocess
import threading
import time
import chess
import chess.engine
from engine_config import BUNDLED_ENGINE, BUNDLED_MAX_DEPTH, ENGINE_NAME, HASH_MB, analysis_threads


def engine_path():
    custom = os.environ.get("STOCKFISH_PATH")
    if custom:
        return Path(custom)
    return BUNDLED_ENGINE if BUNDLED_ENGINE.is_file() else None


class Engine:
    def __init__(self, on_update=None):
        self._on_update = on_update
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._closed = False
        self._requested = None
        self._key = None
        self._generation = 0
        self._sequence = 0
        self._latest = None
        self._active = None
        self._failure = None
        self._limit = None
        self._limit_stop = False
        self.process = None
        self._thread = threading.Thread(target=self._run, daemon=True, name="stockfish-search")
        self._thread.start()

    def set_position(self, board):
        key = board.fen() if board is not None else None
        with self._lock:
            if key == self._key:
                return self._generation
            self._key = key
            self._requested = board.copy() if board is not None else None
            self._generation += 1
            generation = self._generation
            self._latest = None
            active = self._active
            failure = self._failure
        if active is not None:
            try:
                active.stop()
            except chess.engine.EngineError:
                pass
        self._wake.set()
        if failure:
            self._publish(generation, key, {"error": failure, "lines": []})
        return generation

    def set_depth(self, limit):
        """Change where searches stop (None: never) without discarding the current move."""
        with self._lock:
            if limit == self._limit:
                return
            self._limit = limit
            active = self._active
            deep_enough = self._deep_enough()
            if active is not None and deep_enough:
                self._limit_stop = True
        if active is None:
            if not deep_enough:
                self._wake.set()  # Continue a search that an earlier limit ended.
        elif deep_enough:
            try:
                active.stop()
            except chess.engine.EngineError:
                pass

    def _deep_enough(self):
        """Whether the current result needs no more searching. Call with the lock held."""
        lines = self._latest.get("lines") if self._latest else None
        if not lines:
            return False
        return self._latest.get("search_state") == "max_depth" or (
            self._limit is not None and lines[0]["depth"] >= self._limit)

    def snapshot(self):
        with self._lock:
            return self._latest

    def _publish(self, generation, fen, data):
        with self._lock:
            if generation != self._generation or self._closed:
                return
            self._sequence += 1
            self._latest = {"type": "analysis", "position_id": generation,
                            "sequence": self._sequence, "fen": fen, **data}
        if self._on_update:
            self._on_update()

    def _finish_search(self, generation, fen):
        with self._lock:
            latest = self._latest
            if self._closed or generation != self._generation or not latest or not latest.get("lines"):
                return
            data = {key: value for key, value in latest.items()
                    if key not in ("type", "position_id", "sequence", "fen")}
        if data.get("search_state") != "max_depth":
            data["search_state"] = "complete"
        self._publish(generation, fen, data)

    def _run(self):
        try:
            path = engine_path()
            if path is None or not path.is_file():
                raise RuntimeError("Stockfish is missing. Run setup_app.py and restart.")
            # Below-normal priority lets a new frame or arrow interrupt the search threads.
            kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name == "nt" else {}
            self.process = chess.engine.SimpleEngine.popen_uci(str(path), timeout=10, **kwargs)
            self.process.configure({"Threads": analysis_threads(), "Hash": HASH_MB})
            max_depth = BUNDLED_MAX_DEPTH if not os.environ.get("STOCKFISH_PATH") and self.process.id.get("name") == ENGINE_NAME else None
            while True:
                self._wake.wait()
                self._wake.clear()
                with self._lock:
                    if self._closed:
                        break
                    board, generation = self._requested, self._generation
                    done = self._deep_enough()
                    known = self._latest if self._latest and self._latest.get("lines") else None
                    self._limit_stop = False
                if board is None or done:
                    continue
                fen = board.fen()
                # Stockfish 19 exits on malformed positions. Keep bad recognition
                # input out of the process so the next readable board can recover.
                if not board.is_valid():
                    self._publish(generation, fen, {"error": "Waiting for a valid chess position.", "lines": []})
                    continue
                outcome = board.outcome()
                if outcome:
                    self._publish(generation, fen, {"game_over": outcome.termination.name.replace("_", " ").title(),
                                                    "result": outcome.result(), "lines": []})
                    continue
                started = time.perf_counter()
                # When continuing a finished search, keep its move until this one is as deep.
                known_depth = known["lines"][0]["depth"] if known else 0
                if known:
                    self._publish(generation, fen, {key: value for key, value in known.items()
                                                    if key not in ("type", "position_id", "sequence", "fen")}
                                  | {"search_state": "searching"})
                # No time/depth limit: publish early, continue iterative deepening.
                analysis = self.process.analysis(board, multipv=1)
                with self._lock:
                    self._active = analysis
                    obsolete = generation != self._generation or self._closed
                if obsolete:
                    analysis.stop()
                try:
                    for info in analysis:
                        with self._lock:
                            obsolete = generation != self._generation or self._closed
                        if obsolete:
                            analysis.stop()
                            break
                        pv = info.get("pv")
                        if not pv or "score" not in info or info.get("upperbound") or info.get("lowerbound"):
                            continue
                        if info.get("depth", 0) < known_depth:
                            continue
                        work = board.copy()
                        variation = []
                        for move in pv[:10]:
                            if move not in work.legal_moves:
                                break
                            variation.append(work.san(move))
                            work.push(move)
                        if not variation:
                            continue
                        score = info["score"].white()
                        line = {"san": variation[0], "uci": pv[0].uci(), "from": chess.square_name(pv[0].from_square),
                                "to": chess.square_name(pv[0].to_square), "pv": variation,
                                "depth": info.get("depth", 0), "cp": score.score(), "mate": score.mate()}
                        at_max = max_depth is not None and line["depth"] >= max_depth
                        self._publish(generation, fen, {"lines": [line], "name": self.process.id.get("name", "Stockfish"),
                                                        "elapsed_ms": round((time.perf_counter()-started)*1000),
                                                        "nodes": info.get("nodes", 0), "max_depth": max_depth,
                                                        "search_state": "max_depth" if at_max else "searching"})
                        if at_max:
                            # Infinite UCI mode busy-waits at the engine ceiling.
                            # Release its CPU while keeping the final result visible.
                            analysis.stop()
                            break
                        with self._lock:
                            reached = generation == self._generation and self._deep_enough()
                            if reached:
                                self._limit_stop = True
                        if reached:
                            analysis.stop()
                            break
                finally:
                    analysis.stop()
                    analysis.wait()
                    with self._lock:
                        if self._active is analysis:
                            self._active = None
                self._finish_search(generation, fen)
                with self._lock:
                    # The setting was raised while this search was stopping.
                    resume = self._limit_stop and generation == self._generation and not self._deep_enough()
                if resume:
                    self._wake.set()
        except Exception as exc:
            with self._lock:
                self._failure = str(exc)
                generation, fen = self._generation, self._key
            self._publish(generation, fen, {"error": str(exc), "lines": []})
        finally:
            if self.process:
                try:
                    self.process.quit()
                except (chess.engine.EngineError, TimeoutError):
                    self.process.close()

    def close(self):
        with self._lock:
            self._closed = True
            active = self._active
        if active:
            try:
                active.stop()
            except chess.engine.EngineError:
                pass
        self._wake.set()
        self._thread.join(timeout=5)
        if self._thread.is_alive() and self.process:
            self.process.close()
