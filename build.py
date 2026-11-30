"""Build the one-click app for the OS you run this on (PyInstaller can't cross-compile).

    pip install -r requirements.txt -r requirements-browser.txt pyinstaller
    python build.py             # standard exe (used by the installer; data in %LOCALAPPDATA%)
    python build.py --portable  # "ISP Compare Portable.exe": data always beside the exe

Windows -> dist/ISP Compare.exe   (one file; double-click, a console window shows it's running)
macOS   -> dist/ISP Compare.app   (double-click; stop it with Quit in the dashboard)
Users don't need Python. Page loads use their installed Chrome or Edge.
"""
import os
import sys

import PyInstaller.__main__

HERE = os.path.dirname(os.path.abspath(__file__))
SEP = os.pathsep

args = [
    os.path.join(HERE, "app.py"),
    "--name", "ISP Compare Portable" if "--portable" in sys.argv else "ISP Compare",
    "--noconfirm", "--clean",
    "--distpath", os.path.join(HERE, "dist"),
    "--workpath", os.path.join(HERE, "build"),
    "--specpath", os.path.join(HERE, "build"),
    "--add-data", f"{os.path.join(HERE, 'static')}{SEP}static",
    # loaded dynamically: dnspython rdata types, uvicorn protocol/loop backends
    "--collect-submodules", "dns",
    "--collect-submodules", "uvicorn",
    "--hidden-import", "iphlp",
]
if sys.platform == "darwin":
    args += ["--windowed", "--osx-bundle-identifier", "com.example.ispcompare"]
else:
    args += ["--onefile", "--console"]

PyInstaller.__main__.run(args)
print("\nBuilt:", os.path.join(HERE, "dist"))
