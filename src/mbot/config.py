"""Rutas y configuración local de MBot."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]

_DATA_ENV = os.environ.get("MBOT_DATA_DIR")
DATA_DIR = Path(_DATA_ENV).expanduser().resolve() if _DATA_ENV else (BASE_DIR / "data")

DB_PATH = DATA_DIR / "mbot.db"
MEDIA_DIR = DATA_DIR / "media"
LEGACY_CATALOG = DATA_DIR / "products.yaml"
LOG_PATH = DATA_DIR / "mbot.log"

GECKODRIVER_PATH = BASE_DIR / ("geckodriver.exe" if os.name == "nt" else "geckodriver")
FIREFOX_PROFILE = Path(
    os.environ.get("MBOT_FIREFOX_PROFILE", str(Path.home() / "firefox-marionette-profile"))
).expanduser()
MARIONETTE_PORT = int(os.environ.get("MBOT_MARIONETTE_PORT", "2828"))
MESSAGES_URL = "https://www.facebook.com/messages"
FACEBOOK_URL = "https://www.facebook.com"

APP_HOST = os.environ.get("MBOT_HOST", "127.0.0.1")
APP_PORT = int(os.environ.get("MBOT_PORT", "8765"))

# Tiempos del worker (segundos)
POLL_SECONDS = 3.0
CONVERSATION_GAP_SECONDS = 4.0
THREAD_RETRY_COOLDOWN = 300.0
QUICK_SCAN_INTERVAL = 4.0
DEEP_SCAN_INTERVAL = 6 * 60 * 60
SCAN_MAX_AGE_DAYS = 3

# Envíos automáticos
OUTBOUND_GAP_MIN_SECONDS = 30.0
OUTBOUND_GAP_MAX_SECONDS = 60.0
MEDIA_TO_TEXT_DELAY_SECONDS = 10.0

# Recordatorios
REMINDER_MIN_DAYS = 2
REMINDER_MAX_DAYS = 3
REMINDER_DISCARD_DAYS = 2
DEFAULT_REMINDER_MESSAGE = (
    "Si tienes dudas estoy atento. De estar interesad@ y deseas pautar una entrega, "
    "me compartes tu whatsapp. ¡Feliz dia!"
)
DEFAULT_PHONE_REQUEST_REPLY = (
    "Solo tomamos pedidos mediante WhatsApp. ¿Me compartes tu número?"
)

# Límites de archivos
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".3gp"}
ALLOWED_MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_REQUEST_BYTES = 500 * 1024 * 1024

# Chats del sistema que no deben tratarse como compradores.
SYSTEM_CHAT_NAMES = {
    "facebook marketplace assistant",
    "meta business support",
    "marketplace",
}

LEGACY_PRODUCTS_TITLE = "Productos importados de products.yaml"
