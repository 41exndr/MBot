# MBot - Asistente de Marketplace

Bot automatizado para responder mensajes de Facebook Marketplace utilizando Selenium y Firefox.

## Requisitos
- Python 3.10+
- Firefox instalado
- Ejecutar `pip install -r requirements.txt` para instalar las dependencias.

## Instalación desde cero
1. Clonar el repositorio.
2. Descargar `geckodriver.exe` (versión para Windows) desde https://github.com/mozilla/geckodriver/releases y colocarlo en la carpeta raíz `MBot`.
3. Crear entorno virtual: `python -m venv venv`
4. Activar entorno virtual: `.\venv\Scripts\activate` (Windows)
5. Instalar dependencias: `pip install -r requirements.txt`

## Instrucciones de uso

1. **Abrir Firefox en modo automatización:**
   Ejecuta el script en `scripts/launch_firefox.bat` (Windows) o `scripts/launch_firefox.sh` (Linux/Mac).
   *Nota: La primera vez, deberás iniciar sesión en Facebook y abrir Messenger.*

2. **Configurar Productos:**
   Edita `data/products.yaml` para añadir o modificar tus productos, precios y mensajes automáticos.

3. **Ejecutar el Bot:**
   Desde la carpeta raíz `MBot`, ejecuta en la terminal:
   ```bash
   python src/main.py

## Notas Adicionales

   - El bot solo responderá a chats que tengan el indicador de "No leído" en la lista de Messenger.

   - Puedes detener el bot en cualquier momento presionando Ctrl + C en la terminal.