"""Identify the exact code a running server was started from."""
from pathlib import Path
import hashlib

ROOT = Path(__file__).resolve().parent


def build_id():
    digest = hashlib.sha256()
    for path in sorted([*ROOT.glob("*.py"), *(ROOT / "static").iterdir()]):
        if path.is_file():
            digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:16]
