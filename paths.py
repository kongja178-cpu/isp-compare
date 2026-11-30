"""Where results live. From source: ./data next to the code (the MCP server reads
it there). As a packaged app (PyInstaller) the code sits in a temp folder, so data
goes to the user's app-data folder and survives updates of the .exe / .app."""
import os
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
APP_NAME = "ISP Compare"


_cached = None


def _writable(d):
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / f".write-test-{os.getpid()}"
        probe.write_text("")
        probe.unlink()
        return True
    except OSError:
        return False


def data_dir():
    global _cached
    if _cached is None:
        d = _pick_dir()
        if not _writable(d):
            # e.g. portable exe run from a read-only share or from inside a zip
            fallback = _user_dir()
            print(f"Data folder {d} is not writable - saving results in {fallback} instead.")
            d = fallback
            d.mkdir(parents=True, exist_ok=True)
        _cached = d
    return _cached


def _user_dir():
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return Path.home() / ".local" / "share" / "isp-compare"


def _pick_dir():
    if os.environ.get("ISP_COMPARE_DATA"):
        d = Path(os.environ["ISP_COMPARE_DATA"])
    elif not FROZEN:
        d = Path(__file__).resolve().parent / "data"
    elif FROZEN and (
        "portable" in Path(sys.executable).stem.lower()
        or (Path(sys.executable).parent / "portable.txt").exists()
    ):
        # portable mode: the "ISP Compare Portable" build, or any build with an empty
        # portable.txt next to it, keeps results in ./data beside the exe so it can
        # run from a USB stick or shared folder and leave nothing on the PC
        d = Path(sys.executable).parent / "data"
    else:
        d = _user_dir()
    return d
