# Security Policy

## Supported Versions

Security fixes are applied to the latest `main` branch and published in the newest release.

| Version | Supported |
| :--- | :--- |
| `1.0.x` | Yes |
| `0.x` (alpha and beta) | No |

## Security Architecture

AT Launcher is designed as a **local-only desktop application** with zero telemetry and no external backend accounts:

- **Loopback-Only UI Bridge:** The internal Python HTTP server binds strictly to `127.0.0.1` on an ephemeral high port and never listens on `0.0.0.0` or external interfaces.
- **Per-Session Token & Origin Protection:** Every state-changing `POST /api/*` request requires both a valid loopback `Host`/`Origin` header and a per-process cryptographic token (`X-AT-Token` generated with `secrets.token_urlsafe`) verified in constant time via `secrets.compare_digest`.
- **Safe Archive Extraction:** All `.zip` mod archives and `.r2z` profile bundles validate resolved target paths (`.resolve()`) against the destination directory to block Zip-Slip (`../`) and symlink path traversal.
- **No Shell Command Injection:** External processes (Steam, Proton, Wine, native executables, and desktop filedialogs) are invoked strictly as argument arrays (`subprocess.Popen([...])` without `shell=True`).
- **Verified Updates:** App updates are only taken from this repository's GitHub releases and must match the SHA-256 GitHub lists for the file before they are opened. They are installed only when the user asks.
- **Restricted Artwork Preview:** Local file previews only serve verified image file extensions within a strict size cap.

## Reporting a Vulnerability

If you discover a security issue in AT Launcher, please report it responsibly via [GitHub Security Advisories](https://github.com/atpotatoe/at-launcher/security/advisories/new) rather than opening a public issue with exploit details. Include steps to reproduce and your operating system (Linux distribution or Windows version).
