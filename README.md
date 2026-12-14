# MBot 2.0 · Copiloto local para Facebook Marketplace

MBot revisa los chats no leídos de tu carpeta **Marketplace**, te propone una respuesta y **solo envía cuando tú apruebas**. Todo corre en tu PC: no hay servidor en la nube, no hay suscripción y no se usa IA ni ninguna API de pago.

## Qué incluye

- **Bandeja de aprobación local** (`http://127.0.0.1:8765`): te muestra comprador, publicación, últimos mensajes, respuesta sugerida, adjuntos y botones para aprobar, editar o ignorar.
- **Gestor de productos visual**: título, precio en USD, precio en bolívares, estado (disponible, reservado, vendido), palabras clave, mensaje preferido, mensaje si está vendido, imágenes y videos. Ya no se edita a mano el YAML.
- **Detección de no leídos** dentro de la carpeta Marketplace, que es distinta de la pestaña general "Unread".
- **Adjuntos**: envía las imágenes o videos del producto en el mismo envío aprobado.
- **Estado persistente** en SQLite: borradores, historial, productos y ajustes sobreviven al cierre de la app.
- **Avisos en el navegador** y contador en la pestaña cuando aparece un borrador nuevo.
- **Pausa del escaneo** para dejar de buscar chats nuevos sin cerrar la app.
- **Importación automática** del antiguo `data/products.yaml` la primera vez que se crea la base de datos.

## Requisitos

- Windows 10/11.
- Python 3.10 o superior (probado con 3.13).
- Firefox instalado.
- `geckodriver.exe` en la raíz de `MBot` (ya viene en este proyecto).
- Las dependencias de `requirements.txt`.

## Instalación

Desde la carpeta `MBot`:

```powershell
python -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
```

Si ya tienes el `venv` creado en este equipo, puedes saltar la creación e instalación. Si `geckodriver.exe` no existe en la raíz, descárgalo de https://github.com/mozilla/geckodriver/releases y colócalo ahí.

## Uso diario

1. Haz doble clic en **`run_copilot.bat`** (o ejecuta `python src/main.py`).
2. Se abrirá la interfaz en `http://127.0.0.1:8765` y una ventana de Firefox dedicada a MBot.
3. La primera vez, inicia sesión en Facebook en esa ventana. Si Messenger pide el PIN de cifrado, escríbelo ahí. MBot no maneja tu contraseña.
4. Ve a **Productos** y revisa los productos importados. Añade o corrige precios, palabras clave, mensajes e imágenes/videos.
   - Las variables disponibles en los mensajes son `{titulo}`, `{precio_usd}`, `{precio_bcv_usd}` y `{nombre}`.
   - Para distinguir variantes, usa claves específicas, por ejemplo `4 en 1` o `5 en 1`.
5. En **Bandeja** verás los borradores. Revisa, edita si hace falta, elige el producto si no se reconoció y pulsa **Aprobar y enviar**. Si no quieres responder, pulsa **Ignorar**.
6. El botón **Pausar escaneo** deja de buscar chats no leídos nuevos. Los envíos que ya aprobaste siguen su curso.

Para cerrar todo, cierra la ventana de la consola (o pulsa `Ctrl+C`). Firefox puede quedarse abierto; MBot se reconecta la próxima vez.

### Otros modos

```powershell
python src/main.py --no-worker        # solo la interfaz, sin automatizar Facebook
python src/main.py --port 8766        # usar otro puerto local
python src/main.py --no-browser       # no abrir el navegador automáticamente
```

Si Firefox no arranca solo, ejecuta `scripts/launch_firefox.bat` y vuelve a lanzar MBot.

## Cómo detecta los chats no leídos

La pestaña general "Unread" de Messenger **no incluye** los chats que están en la carpeta Marketplace; por eso MBot trabaja directamente dentro de esa carpeta:

1. Abre la lista de chats y hace clic en la carpeta **Marketplace**.
2. Busca las filas que tienen el indicador accesible **"Unread message:"**.
3. Las filas están en una lista virtualizada. La primera vez (o si pasaron más de 6 horas) hace una búsqueda completa, que puede tardar uno o dos minutos si tienes muchos chats, siempre que no tengas borradores pendientes; después vigila la parte superior para detectar mensajes nuevos. La búsqueda completa se repite cada 6 horas en esas mismas condiciones.
4. Al abrir un chat para leer su historial, Messenger lo marca como leído. La interfaz te avisa de esto. Después de leerlo, MBot crea el borrador y espera tu aprobación.
5. Se ignoran los mensajes automáticos de seguridad de Facebook ("If you plan to meetup…") y avisos del tipo "Jose started this chat".

Si la interfaz de Facebook no está en inglés, los textos accesibles de los mensajes pueden cambiar y la extracción puede fallar. Esta versión está pensada para la interfaz en inglés.

## Envíos y archivos

- Los borradores se crean con el **mensaje preferido** del producto. Si no se reconoce el producto, el borrador queda sin texto para que lo escribas o elijas el producto.
- Los mensajes se escriben de forma pausada y se envían con el botón propio de Messenger.
- Las imágenes y videos del producto se adjuntan al mismo chat. Messenger suele aceptar adjuntos de hasta ~25 MB; los archivos más pesados pueden fallar.
- Si un producto está marcado como **Vendido**, se sugiere el "Mensaje si está vendido" y no se adjuntan archivos por defecto.
- Los productos se guardan en `data/mbot.db` y los archivos en `data/media/`. El antiguo `data/products.yaml` solo se usa como semilla la primera vez.

## Qué datos se tocan y qué no

- No hay conexión con servidores de MBot. La interfaz escucha solo en `127.0.0.1`.
- No se envía nada a una IA externa; las respuestas salen de tus plantillas.
- Solo se responden conversaciones nuevas o con mensajes no leídos de la carpeta Marketplace. MBot no inicia conversaciones con desconocidos ni escribe a chats que no estén en esa carpeta.
- No se envían mensajes sin que pulses **Aprobar y enviar**.

## Coste

Cero costes recurrentes: no hay suscripciones, hosting ni API de pago. Lo único que consume es tu PC mientras la app está abierta. Si en el futuro quieres respuestas generadas por IA, habría que añadir una API opcional y ahí sí se pagaría por uso; esta versión no lo hace.

## Avisos y limitaciones

- Esto es automatización del navegador, **no una API oficial de Meta**. Automatizar respuestas puede infringir los términos de Facebook y exponer tu cuenta a restricciones. Úsalo bajo tu responsabilidad; no lo uses para spam ni mensajes masivos.
- No uses la ventana de Firefox de automatización mientras MBot está trabajando: el bot la mueve, hace clic y cambia de chat.
- La lista de chats cambia con frecuencia cuando Facebook actualiza su interfaz; si deja de funcionar, habrá que ajustar los selectores de `src/mbot/automation.py`.
- Abrir un chat desde MBot lo marca como leído en Messenger.
- No ejecutes dos copias de MBot a la vez con el mismo perfil de Firefox.
- El uso de `scripts/launch_firefox.bat` es opcional; MBot lanza Firefox por su cuenta con el perfil `firefox-marionette-profile`.

## Archivos importantes

| Archivo | Para qué sirve |
| --- | --- |
| `run_copilot.bat` | Inicio rápido en Windows |
| `src/main.py` | Arranque de la interfaz y del worker |
| `src/mbot/automation.py` | Selenium, detección de no leídos, lectura y envío |
| `src/mbot/worker.py` | Cola de aprobación, escaneo y envíos |
| `src/mbot/web.py` | Interfaz Flask y API local |
| `src/mbot/db.py` | SQLite y lógica de borradores |
| `src/mbot/products.py` | Coincidencia de productos y plantillas |
| `data/mbot.db` | Base de datos local (no se sube a Git) |
| `data/media/` | Imágenes y videos subidos (no se sube a Git) |
| `data/mbot.log` | Registro de actividad local |

## Problemas frecuentes

- **"No se encontró Firefox"**: instala Firefox o define `MBOT_FIREFOX_EXE` con la ruta del ejecutable.
- **"Inicia sesión en Facebook..."**: inicia sesión en la ventana de Firefox de MBot; no en tu Firefox normal.
- **"Messenger pide tu PIN de cifrado..."**: escríbelo en esa ventana y el bot continuará.
- **"No se pudo abrir la carpeta Marketplace"**: revisa que la ventana de Firefox esté en Mensajes y que la interfaz esté en inglés. Si sigue fallando, revisa `data/mbot.log`.
- **No aparecen borradores**: espera a que termine la búsqueda inicial o pulsa de nuevo el inicio; la primera búsqueda completa puede tardar si la carpeta tiene muchos chats.
- **No arranca el puerto 8765**: es probable que ya haya otra instancia abierta. Ciérrala o usa `--port 8766`.

## Historial

La versión anterior (respuestas automáticas por plantilla en YAML con Selenium y Firefox) quedó reemplazada por este copiloto. El historial del repositorio conserva esa versión si quieres consultarla.
