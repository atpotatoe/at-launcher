"""CLI & Desktop entrypoint for AT Launcher."""

from __future__ import annotations

import argparse
import sys
import webbrowser
from typing import Optional

from .server import BackendContext, start_api_server


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="at-launcher",
        description="AT Launcher — Mod manager and game launcher for Linux (Steam, Proton, and standalone local games)",
    )
    parser.add_argument("--game", default="", help="Open a specific game directly by slug")
    parser.add_argument("--headless", action="store_true", help="Ejecutar solo el servidor web local sin ventana GTK")
    parser.add_argument("--browser", action="store_true", help="Abrir la interfaz en el navegador por defecto")
    parser.add_argument("--host", default="127.0.0.1", help="Host para el servidor local (por defecto 127.0.0.1)")
    parser.add_argument("--port", type=int, default=0, help="Puerto local (0 = automático)")
    parser.add_argument("uri", nargs="?", default="", help="Enlace ror2mm:// de Thunderstore (opcional)")

    args = parser.parse_args(argv)
    ror2mm_uri = args.uri if args.uri.lower().startswith("ror2mm://") else ""

    if args.headless or args.browser:
        ctx = BackendContext()
        if args.game:
            ctx.storage.settings.last_game = args.game.strip().lower()
            ctx.storage.save_settings()
        srv, url = start_api_server(ctx, host=args.host, port=args.port, background=False)
        print(f"AT Launcher escuchando en {url}", flush=True)
        if args.browser:
            webbrowser.open(url)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.shutdown()
            srv.server_close()
        return 0

    from .desktop import run_desktop_app

    return run_desktop_app(
        initial_game=args.game,
        ror2mm_uri=ror2mm_uri,
        port=args.port,
    )


if __name__ == "__main__":
    sys.exit(main())
