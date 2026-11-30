# Download ISP Compare (Windows 10/11, 64-bit)

The exe is published as a GitHub Release, not stored in the repository (it is ~80 MB).

- **Direct download (always the latest):** https://github.com/kongja178-cpu/isp-compare/releases/latest/download/ISP.Compare.exe
- **Release page, checksums and notes:** https://github.com/kongja178-cpu/isp-compare/releases/latest

Verify before running: `certutil -hashfile ISP.Compare.exe SHA256` must match `SHA256SUMS.txt` on the release page.

No install and no Python needed. The exe is not code-signed, so SmartScreen may warn: *More info -> Run anyway*.

**Portable mode:** put an empty file named `portable.txt` next to `ISP.Compare.exe` to keep results in a `data\` folder beside it.
