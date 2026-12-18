"""Platform-neutral mod sources, mod loaders and game-folder deployment shared by the Linux and Windows apps.

Rules for this package:
- Only the standard library and `requests` may be imported here.
- Never import `atlauncher_app` or `atlauncher_win`; the apps import this package, not the other way round.
- Anything platform-specific (Proton, Wine prefixes, Doorstop shims) is passed in by the app.
"""

SHARED_API_VERSION = 1
