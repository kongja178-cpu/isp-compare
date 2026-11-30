# Download ISP Compare (Windows)

**Windows 10/11, 64-bit only.** On macOS/Linux/Android run it from source (see the main README).

| File | What it is | Direct download |
|---|---|---|
| `ISP.Compare.exe` | One file, double-click to start (a console window opens and the dashboard opens in your browser) | [Download](https://github.com/kongja178-cpu/isp-compare/releases/latest/download/ISP.Compare.exe) |
| `SHA256SUMS.txt` | Checksums to verify the file | [Download](https://github.com/kongja178-cpu/isp-compare/releases/latest/download/SHA256SUMS.txt) |

All versions: [Releases](https://github.com/kongja178-cpu/isp-compare/releases).

## Verify the file (recommended)
```
certutil -hashfile ISP.Compare.exe SHA256
```
The result must match `SHA256SUMS.txt`.

## Portable mode
Create an empty file named `portable.txt` next to the exe to keep results in a `data` folder beside it (USB stick, shared folder). Otherwise results go to `%LOCALAPPDATA%\ISP Compare\`.

## "Windows protected your PC" (SmartScreen)
The exe is **not code-signed yet**, so Windows may warn. Click **More info -> Run anyway**, only for a file downloaded from this repository's Releases page and verified with the checksum.

Page-load tests use your installed Chrome or Edge. Security reports: see [SECURITY.md](../SECURITY.md).
