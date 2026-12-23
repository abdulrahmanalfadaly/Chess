"""Download the engine and reference pieces once. Screenshots never leave this PC."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import struct
import tempfile
import urllib.request
import zipfile
from engine_config import BUNDLED_ENGINE, ENGINE_ASSET, ENGINE_BINARY, ENGINE_NAME, ENGINE_TAG

ROOT = Path(__file__).resolve().parent


def download(url, path):
    request = urllib.request.Request(url, headers={"User-Agent": "ChessLens-local/1.0"})
    with urllib.request.urlopen(request, timeout=90) as response:
        data = response.read()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def main():
    engine_dir = ROOT / "engine"
    if not BUNDLED_ENGINE.is_file():
        print(f"Downloading {ENGINE_NAME} from the official release...", flush=True)
        request = urllib.request.Request(
            f"https://api.github.com/repos/official-stockfish/Stockfish/releases/tags/{ENGINE_TAG}",
            headers={"User-Agent": "ChessLens-local/1.0"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            release = json.load(response)
        asset = next(a for a in release["assets"] if a["name"] == ENGINE_ASSET)
        engine_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="stockfish-install-", dir=engine_dir) as staging:
            stage = Path(staging)
            archive = stage / ENGINE_ASSET
            data = download(asset["browser_download_url"], archive)
            digest = asset.get("digest", "")
            if digest != "sha256:" + hashlib.sha256(data).hexdigest():
                raise RuntimeError("Stockfish download checksum mismatch. Run setup again.")
            with zipfile.ZipFile(archive) as zipped:
                for item in zipped.infolist():
                    target = (stage / item.filename).resolve()
                    if not target.is_relative_to(stage.resolve()):
                        raise RuntimeError("Unexpected path in engine archive")
                zipped.extractall(stage)
            if not (stage / "stockfish" / ENGINE_BINARY).is_file():
                raise RuntimeError("Stockfish archive is missing the expected engine executable.")
            BUNDLED_ENGINE.parent.parent.mkdir(parents=True, exist_ok=True)
            # Keep previous releases available; never select them by filename order.
            (stage / "stockfish").replace(BUNDLED_ENGINE.parent)

    def get_piece(name):
        target = ROOT / "assets" / "pieces" / "neo" / f"{name}.png"
        if not target.exists():
            download(f"https://images.chesscomfiles.com/chess-themes/pieces/neo/150/{name}.png", target)

    print("Preparing Chess.com Neo piece references...", flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(get_piece, [c + p for c in "wb" for p in "pnbrqk"]))
    icon = ROOT / "assets" / "pieces" / "chess-lens.ico"
    image = (icon.parent / "neo" / "wn.png").read_bytes()
    if not icon.exists() and image.startswith(b"\x89PNG") and len(image) > 24:
        # An icon file can hold a PNG as is: a header, one directory entry, then the image.
        width, height = struct.unpack(">II", image[16:24])
        icon.write_bytes(struct.pack("<3H4B2H2I", 0, 1, 1, width % 256, height % 256, 0, 0, 1, 32, len(image), 22) + image)
    print("Ready.", flush=True)


if __name__ == "__main__":
    main()
