#!/usr/bin/env bash
# launch_firefox.sh
# Lanza Firefox con Marionette activo en un puerto fijo para
# que Selenium (geckodriver --connect-existing) se conecte.
# Usa perfil dedicado + -no-remote para no chocar con tu Firefox normal.

set -euo pipefail

MARIONETTE_PORT="${MARIONETTE_PORT:-2828}"
PROFILE_DIR="${PROFILE_DIR:-$HOME/.firefox-marionette-profile}"
FIREFOX_EXE="${FIREFOX_EXE:-}"

# Localizar Firefox
if [[ -z "$FIREFOX_EXE" ]]; then
    if command -v firefox >/dev/null 2>&1; then
        FIREFOX_EXE="$(command -v firefox)"
    elif [[ -x "/Applications/Firefox.app/Contents/MacOS/firefox" ]]; then
        FIREFOX_EXE="/Applications/Firefox.app/Contents/MacOS/firefox"
    else
        echo "[ERROR] Firefox no encontrado. Define FIREFOX_EXE." >&2
        exit 1
    fi
fi

mkdir -p "$PROFILE_DIR"

# ¿Puerto ya escuchando?
if command -v lsof >/dev/null 2>&1 \
   && lsof -iTCP:"$MARIONETTE_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "[INFO] Puerto $MARIONETTE_PORT ya escuchando. Bot puede ejecutarse directamente."
    exit 0
fi

echo "[INFO] Firefox:           $FIREFOX_EXE"
echo "[INFO] Perfil:            $PROFILE_DIR"
echo "[INFO] Puerto Marionette: $MARIONETTE_PORT"

nohup "$FIREFOX_EXE" \
    -no-remote \
    -marionette \
    -start-debugger-server "$MARIONETTE_PORT" \
    -profile "$PROFILE_DIR" \
    >/dev/null 2>&1 &

echo "[OK] Firefox lanzado (pid $!)."
echo "[SIGUIENTE PASO] Inicia sesión en Facebook, abre Marketplace messenger,"
echo "                 luego ejecuta: python main.py"