"""Remove the parts of the installed libraries that Chess Lens never uses.

Run by setup after installing, with the file that lists what the app needs at every start.
"""
from pathlib import Path
import shutil
import sys

UNUSED = (
    "cv2/opencv_videoio_ffmpeg*.dll",  # Video files; the browser captures the screen.
    "cv2/data/*.xml",  # Face detection.
    "numpy/**/tests",
    "numpy/f2py",  # Fortran compiler support.
    "**/*.pyi",  # Editor hints.
    "**/*.lib",  # Compiling against the libraries.
    "pip",  # Setup recreates the environment instead of updating it.
    "pip-*.dist-info",
)


def trim(site_packages):
    """Delete the unused parts and return how many bytes that freed."""
    freed = 0
    for pattern in UNUSED:
        for path in list(site_packages.glob(pattern)):
            if path.is_dir():
                freed += sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
                shutil.rmtree(path)
            elif path.exists():
                freed += path.stat().st_size
                path.unlink()
    return freed


if __name__ == "__main__":
    # Never touch a Python installation that other programs share.
    if sys.prefix == sys.base_prefix:
        sys.exit("Run this with the Python inside .venv.")
    freed = trim(Path(sys.prefix) / "Lib" / "site-packages")
    for path in (Path(sys.prefix) / "Scripts").glob("pip*.exe"):
        path.unlink()
    if len(sys.argv) > 1:
        site_packages = Path(sys.prefix) / "Lib" / "site-packages"
        needed = sorted(path.name for path in site_packages.iterdir() if path.name != "__pycache__")
        Path(sys.argv[1]).write_text("\n".join(needed), encoding="utf-8")
    print(f"Removed {freed / 2**20:.0f} MB that Chess Lens does not use.", flush=True)
