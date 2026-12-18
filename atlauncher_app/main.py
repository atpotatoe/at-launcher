"""CLI & Desktop entrypoint for AT Launcher."""

from __future__ import annotations

import argparse
import sys
import webbrowser
from typing import Optional

from atlauncher_shared.instance import clear_instance, write_instance

from .server import BackendContext, start_api_server


def _hand_off_nxm(uri: str) -> bool:
    """Give an nxm:// link to the AT Launcher that is already running (True), so no second window opens."""
    from atlauncher_shared.instance import send_to_running

    from .core.storage import get_config_file_path

    return send_to_running(get_config_file_path().parent, "/api/nxm", {"uri": uri})


def _queue_nxm(ctx: BackendContext, uri: str) -> None:
    try:
        ctx.nexus.handle_nxm(uri)
    except Exception:  # noqa: BLE001 - already shown to the user as an event
        pass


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
    parser.add_argument("uri", nargs="?", default="", help="Enlace ror2mm:// de Thunderstore o nxm:// de Nexus Mods (opcional)")

    args = parser.parse_args(argv)
    ror2mm_uri = args.uri if args.uri.lower().startswith("ror2mm://") else ""
    nxm_uri = args.uri if args.uri.lower().startswith("nxm://") else ""
    if nxm_uri and _hand_off_nxm(nxm_uri):
        return 0

    if args.headless or args.browser:
        ctx = BackendContext()
        if args.game:
            ctx.storage.settings.last_game = args.game.strip().lower()
            ctx.storage.save_settings()
        srv, url = start_api_server(ctx, host=args.host, port=args.port, background=False)
        print(f"AT Launcher escuchando en {url}", flush=True)
        config_dir = ctx.storage.config_path.parent
        write_instance(config_dir, url, ctx.api_token)
        if nxm_uri:
            _queue_nxm(ctx, nxm_uri)
        if args.browser:
            webbrowser.open(url)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            clear_instance(config_dir, ctx.api_token)
            srv.shutdown()
            srv.server_close()
        return 0

    from .desktop import run_desktop_app

    return run_desktop_app(
        initial_game=args.game,
        ror2mm_uri=ror2mm_uri,
        port=args.port,
        nxm_uri=nxm_uri,
    )


if __name__ == "__main__":
    sys.exit(main())
