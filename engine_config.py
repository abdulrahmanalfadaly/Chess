"""Pinned engine release and automatic settings for local live analysis."""
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parent
ENGINE_TAG = "sf_19"
ENGINE_NAME = "Stockfish 19"
ENGINE_ASSET = "stockfish-windows-x86-64-universal.zip"
ENGINE_BINARY = "stockfish-windows-x86-64-universal.exe"
BUNDLED_ENGINE = ROOT / "engine" / ENGINE_TAG / "stockfish" / ENGINE_BINARY
# Stockfish 19 src/types.h MAX_PLY=246; src/search.cpp searches through MAX_PLY-1.
BUNDLED_MAX_DEPTH = 245
HASH_MB = 512
# Where the search stops for each depth setting; None keeps searching.
DEPTH_LEVELS = {"low": 12, "medium": 18, "high": 24, "max": None}


def analysis_threads():
    # Leave CPU time for screen recognition and the browser on this 8-thread laptop.
    return max(1, min(4, (os.cpu_count() or 2) // 2))
