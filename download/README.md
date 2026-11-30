# Download ISP Compare (Windows)

**Windows 10/11, 64-bit only.** Not for macOS or Linux (build from source there, see the main README).

| File | What it is | Direct download |
|:---:|:---:|:---:|
| `ISP-Compare-Setup-0.2.0.exe` | Installer | [Download](https://github.com/kongja178-cpu/isp-compare/releases/download/v0.2.0/ISP-Compare-Setup-0.2.0.exe) |
| `ISP-Compare-0.2.0-portable.exe` | No install, run anywhere | [Download](https://github.com/kongja178-cpu/isp-compare/releases/download/v0.2.0/ISP-Compare-0.2.0-portable.exe) |
| `SHA256SUMS.txt` | Checksums to verify the files | [Download](https://github.com/kongja178-cpu/isp-compare/releases/download/v0.2.0/SHA256SUMS.txt) |

All releases and notes: https://github.com/kongja178-cpu/isp-compare/releases

## Which one?

- **Installer:** installs for the current user only (no admin rights needed) into `%LOCALAPPDATA%\Programs\ISP Compare`, adds a Start Menu entry (optional desktop shortcut) and an uninstaller. Results are saved in `%LOCALAPPDATA%\ISP Compare\` and are kept when you uninstall.
- **Portable:** a single exe. Run it from anywhere (USB stick, shared folder). Results are saved in a `data\` folder beside the exe, so nothing is left on the PC.

## Verify and run

Verify before running: `certutil -hashfile <file> SHA256` must match the line in `SHA256SUMS.txt`.

The files are not code-signed, so SmartScreen may warn: *More info -> Run anyway*. Page load checks use the installed Chrome or Edge.
