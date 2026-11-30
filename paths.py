"""Where results live. From source: ./data next to the code (the MCP server reads
it there). As a packaged app (PyInstaller) the code sits in a temp folder, so data
goes to the user's app-data folder and survives updates of the .exe / .app."""
import os
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
APP_NAME = "ISP Compare"


def data_dir():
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
    elif sys.platform == "win32":
        d = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
    elif sys.platform == "darwin":
        d = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        d = Path.home() / ".local" / "share" / "isp-compare"
    d.mkdir(parents=True, exist_ok=True)
    return d
