"""Compare warmed engine response times while screen recognition uses the CPU."""
from pathlib import Path
import json
import random
import statistics
import subprocess
import sys
import threading
import time

import chess
import chess.engine
import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vision import Recognizer, detect_board, grid_score, split_cells

POSITIONS = {
    "starting": chess.STARTING_FEN,
    "after_white_pawn": "1r4nr/p1pk1ppp/3P4/7q/3P4/2Q2N2/PPP2PPP/R1B1K2R b - - 0 1",
    "after_black_knight": "1r5r/p1pknppp/3P4/7q/3P4/2Q2N2/PPP2PPP/R1B1K2R w - - 0 1",
    "middlegame": "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
}
CONFIGS = {
    "17.1_2threads_128MB": (ROOT / "engine/stockfish/stockfish-windows-x86-64.exe", 2, 128),
    "19_2threads_512MB": (ROOT / "engine/sf_19/stockfish/stockfish-windows-x86-64-universal.exe", 2, 512),
    "19_4threads_512MB": (ROOT / "engine/sf_19/stockfish/stockfish-windows-x86-64-universal.exe", 4, 512),
}


def run_trial(name, position):
    path, threads, memory = CONFIGS[name]
    board = chess.Board(POSITIONS[position])
    samples = []
    stop = threading.Event()
    image = cv2.imread(str(ROOT / "tests/fixtures/after-black-knight.png"))
    recognizer = Recognizer(ROOT)
    rect = detect_board(image)

    def scan():
        while not stop.is_set():
            started = time.perf_counter()
            grid_score(image, rect)
            recognizer.read(split_cells(image, rect))
            samples.append((time.perf_counter() - started) * 1000)
            stop.wait(.035)

    with chess.engine.SimpleEngine.popen_uci(str(path), creationflags=subprocess.CREATE_NO_WINDOW) as engine:
        engine.configure({"Threads": threads, "Hash": memory})
        # Warm the network, then clear search history before the timed position.
        engine.analyse(chess.Board(), chess.engine.Limit(time=.05))
        engine.configure({"Clear Hash": None})
        engine.ping()  # Finish clearing memory before timing a ready-engine request.
        worker = threading.Thread(target=scan)
        worker.start()
        first_ms = depth12_ms = None
        latest = {}
        started = time.perf_counter()
        try:
            with engine.analysis(board, chess.engine.Limit(time=1), multipv=1) as analysis:
                for info in analysis:
                    if info.get("pv") and "score" in info and not info.get("upperbound") and not info.get("lowerbound"):
                        assert info["pv"][0] in board.legal_moves
                        elapsed = (time.perf_counter() - started) * 1000
                        if first_ms is None:
                            first_ms = elapsed
                        if depth12_ms is None and info.get("depth", 0) >= 12:
                            depth12_ms = elapsed
                        latest = info
        finally:
            stop.set()
            worker.join()
        return {"config": name, "position": position, "first_move_ms": round(first_ms, 2),
                "depth12_ms": round(depth12_ms, 2) if depth12_ms is not None else None,
                "final_depth": latest["depth"], "nodes": latest["nodes"], "nps": latest["nps"],
                "move": latest["pv"][0].uci(), "scan_median_ms": round(statistics.median(samples), 2)}


def main():
    trials = [(config, position) for _ in range(3) for config in CONFIGS for position in POSITIONS]
    random.Random(19).shuffle(trials)
    rows = []
    for index, (config, position) in enumerate(trials, 1):
        row = run_trial(config, position)
        rows.append(row)
        print(f"{index}/{len(trials)} {json.dumps(row)}", flush=True)
    summary = {}
    for config in CONFIGS:
        group = [row for row in rows if row["config"] == config]
        summary[config] = {field: round(statistics.median(row[field] for row in group if row[field] is not None), 2)
                           for field in ("first_move_ms", "depth12_ms", "final_depth", "nps", "scan_median_ms")}
    destination = ROOT / "test-results/engine-benchmark.json"
    destination.parent.mkdir(exist_ok=True)
    destination.write_text(json.dumps({"method": "Three shuffled trials per position; 1 second search; warm process, cleared hash with readiness barrier before timing; concurrent recognition every scan + 35ms. Depth and nodes are not comparable strength scores across engines. First-move timings exclude process startup and screen acquisition.", "summary": summary, "trials": rows}, indent=2))
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
