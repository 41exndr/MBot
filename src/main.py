"""Arranque del copiloto MBot."""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys
import threading
import webbrowser

from mbot import config
from mbot.db import init_db
from mbot.web import create_app
from mbot.worker import Worker


def configure_logging() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%H:%M:%S"
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    file_handler = logging.handlers.RotatingFileHandler(
        config.LOG_PATH, maxBytes=1_000_000, backupCount=2, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    logging.getLogger("selenium").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MBot · copiloto local para Facebook Marketplace")
    parser.add_argument("--no-browser", action="store_true", help="No abrir la interfaz automáticamente")
    parser.add_argument("--no-worker", action="store_true", help="Levantar solo la interfaz, sin automatizar Firefox")
    parser.add_argument(
        "--no-launch-firefox",
        action="store_true",
        help="No iniciar Firefox automáticamente; usar scripts/launch_firefox.bat",
    )
    parser.add_argument("--host", default=config.APP_HOST, help="Interfaz local a escuchar (por defecto 127.0.0.1)")
    parser.add_argument("--port", type=int, default=config.APP_PORT, help="Puerto local (por defecto 8765)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    configure_logging()
    init_db()

    worker = None
    if not args.no_worker:
        worker = Worker(auto_launch=not args.no_launch_firefox)
        worker.start()

    app = create_app(worker)
    open_host = "127.0.0.1" if args.host in {"0.0.0.0", "::"} else args.host
    url = f"http://{open_host}:{args.port}/"
    logging.getLogger("mbot").info(
        "Interfaz disponible en %s · archivos en %s", url, config.DATA_DIR
    )
    if worker is None:
        logging.getLogger("mbot").warning(
            "Worker desactivado: la interfaz no leerá ni enviará mensajes."
        )
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    try:
        app.run(
            host=args.host,
            port=args.port,
            debug=False,
            use_reloader=False,
            threaded=True,
        )
    except OSError as exc:
        logging.getLogger("mbot").error(
            "No se pudo iniciar el servidor local: %s. "
            "¿Hay otra instancia de MBot abierta? Prueba con --port 8766.",
            exc,
        )
    except KeyboardInterrupt:
        pass
    finally:
        if worker is not None:
            worker.stop()
        logging.getLogger("mbot").info("Hasta luego.")


if __name__ == "__main__":
    main()
