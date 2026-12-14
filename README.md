# MBot 2.1 · Copiloto local para Facebook Marketplace

MBot revisa los chats no leídos de los **últimos 3 días** de tu carpeta **Marketplace**, envía el
mensaje inicial configurado cuando un producto tiene el envío automático activado, te deja en la
bandeja las respuestas de los compradores y envía recordatorios a los chats que quedan sin
respuesta. Todo corre en tu PC: sin servidor en la nube, sin suscripción y sin IA ni APIs de pago.

## Qué incluye

- **Escaneo solo de los últimos 3 días**: la búsqueda completa se detiene en cuanto encuentra
  conversaciones más antiguas. Ya no recorre semanas o meses hacia abajo.
- **Mensaje inicial automático**: para chats nuevos, productos disponibles y con el envío
  automático activado, MBot manda primero las imágenes/videos del producto, espera ~10 segundos
  y después manda el mensaje inicial. Entre un chat y otro respeta una pausa aleatoria de 30 a 60
  segundos.
- **Bandeja manual**: las respuestas de los compradores llegan como borradores para que las
  revises, edites y envíes. El chat nuevo que no se pudo automatizar también queda en la bandeja.
- **Botón verde de WhatsApp**: si el comprador comparte un número móvil venezolano, la tarjeta
  muestra un botón para abrir WhatsApp directo a ese número.
- **Recordatorios**: si después de tu último mensaje el comprador no responde, MBot envía un
  recordatorio entre 2 y 3 días después. Si tampoco responde, el lead se descarta. Hay una sección
  **Recordatorios** para ver el estado y editar el mensaje.
- **Gestor de productos visual**: título, precio en USD, precio en bolívares, estado, palabras
  clave, **mensaje inicial**, mensaje si está vendido, imágenes y videos.
- **Detección de variantes**: MBot no confunde un producto `4 en 1` con uno `5 en 1`; si los
  números no coinciden, el chat pasa a la bandeja.
- **Detección de no leídos** dentro de la carpeta Marketplace, que es distinta de la pestaña
  general "Unread".
- **Estado persistente** en SQLite: productos, borradores, historial y ajustes sobreviven al
  cierre de la app.
- **Avisos en el navegador** y contador en la pestaña cuando aparece un borrador nuevo.
- **Pausa del escaneo** sin cerrar la app. Los borradores que apruebes se pueden enviar incluso
  con el escaneo detenido.
- **Importación automática** del antiguo `data/products.yaml` la primera vez que se crea la base
  de datos. Los productos importados empiezan con el envío automático **desactivado** para que los
  revises antes.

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

Si ya tienes el `venv` creado en este equipo, puedes saltar la creación e instalación. Si
`geckodriver.exe` no existe en la raíz, descárgalo de
https://github.com/mozilla/geckodriver/releases y colócalo ahí.

## Uso diario

1. Haz doble clic en **`run_copilot.bat`** (o ejecuta `python src/main.py`).
2. Se abrirá la interfaz en `http://127.0.0.1:8765`. **No se abre Firefox ni se escanea nada
   todavía**: el bot arranca detenido, como indica la píldora de estado.
3. Ve a **Productos** y revisa los productos importados:
   - Añade o corrige precios, palabras clave, mensaje inicial e imágenes/videos.
   - Si tienes variantes, crea un producto por cada una. Por ejemplo, uno para `4 en 1` con el
     número en el título o en las palabras clave, y otro para `5 en 1`.
   - Activa **Enviar el mensaje inicial automáticamente a chats nuevos** solo en los productos
     que ya estén listos. Los productos importados vienen desactivados por seguridad.
4. En **Bandeja**, pulsa **Escanear**. Ahí se abre Firefox (si no estaba abierto) y, la primera
   vez, inicia sesión en Facebook en esa ventana. Si Messenger pide el PIN de cifrado, escríbelo
   ahí. MBot no maneja tu contraseña.
5. MBot revisará los chats no leídos de los últimos 3 días:
   - Si el chat es nuevo, el producto está disponible y tiene el envío automático activado, manda
     primero los archivos y luego el mensaje inicial sin pedir aprobación.
   - Si el producto no está listo o el chat no cumple las condiciones, deja el borrador para que
     lo atiendas.
   - Las respuestas de los compradores aparecen como borradores manuales. Revisa, edita, elige
     archivos si hace falta y pulsa **Aprobar y enviar**.
6. El botón **Pausar escaneo** deja de buscar chats nuevos y de enviar mensajes iniciales y
   recordatorios. Los borradores que ya aprobaste se siguen enviando.
7. Revisa **Recordatorios** para ver qué chats están esperando respuesta, cuáles ya recibieron el
   recordatorio y cuáles se descartaron. Desde ahí puedes editar el texto del recordatorio y la
   respuesta sugerida cuando el comprador pide tu número.

Para cerrar todo, cierra la ventana de la consola (o pulsa `Ctrl+C`). Firefox puede quedarse
abierto; MBot se reconecta la próxima vez.

### Otros modos

```powershell
python src/main.py --no-worker        # solo la interfaz, sin automatizar Facebook
python src/main.py --port 8766        # usar otro puerto local
python src/main.py --no-browser       # no abrir el navegador automáticamente
```

Si Firefox no arranca solo, ejecuta `scripts/launch_firefox.bat` y vuelve a lanzar MBot. El
perfil de automatización sigue siendo `firefox-marionette-profile`.

## Envío automático: reglas exactas

El mensaje inicial se envía solo si se cumplen **todas** estas condiciones:

- Es un chat nuevo (Messenger muestra el aviso de "started this chat") y no hay mensajes tuyos
  anteriores.
- El producto se reconoce con seguridad y está en estado **Disponible**.
- El producto tiene activada la casilla **Enviar el mensaje inicial automáticamente**.
- El campo **Mensaje inicial** no está vacío.
- El comprador no compartió un número de teléfono (ni en el chat ni en un mensaje anterior).
- La conversación no tiene ya un borrador manual. Si un chat nuevo no se pudo automatizar, se
  queda en la bandeja y no se intenta de nuevo por su cuenta.

El orden del envío es: imágenes/videos → espera de ~10 segundos mientras MBot escribe → mensaje
inicial. Después de terminar el envío de un chat, MBot espera entre 30 y 60 segundos antes de
tocar otro. Si el mensaje inicial falla (por ejemplo, porque Facebook pidió iniciar sesión), MBot
deja un borrador con el texto para que no se pierda el contacto.

La pausa de 30-60 segundos se aplica a todos los envíos, incluidos los que apruebas a mano.

## Bandeja manual y WhatsApp

- La bandeja ya no rellena las respuestas con el mensaje inicial. Los mensajes manuales están en
  blanco salvo dos excepciones: cuando el comprador parece pedir un número de teléfono y cuando
  un chat nuevo de un producto vendido sugiere el mensaje de vendido.
- **Usar mensaje inicial** sirve para insertar el texto del producto en una respuesta manual y
  marcar sus archivos. No se ejecuta solo: siempre tienes que pulsar **Aprobar y enviar**.
- Cambiar el producto seleccionado **no reescribe** el texto que ya hayas escrito. Las imágenes
  del producto nuevo empiezan sin seleccionar.
- Si los números del título del chat y del producto seleccionado no coinciden (por ejemplo,
  `4 en 1` frente a `5 en 1`), la tarjeta muestra un aviso para que revises la variante antes de
  enviar.
- Si el comprador escribe un móvil venezolano, se reconoce un número con prefijos **0412, 0414,
  0416, 0422, 0424 o 0426** (también en formatos con `+58`, sin cero, con espacios, guiones o
  puntos). Los teléfonos fijos como `0212` no se reconocen.
- La tarjeta muestra el número y un botón verde **Abrir WhatsApp** que lleva a
  `https://wa.me/58…`. Abrirlo no envía nada desde MBot.
- Si el comprador dice cosas como "número de teléfono" o "tu número" pero no comparte ninguno,
  el borrador se precarga con la respuesta configurada en **Recordatorios**. Puedes cambiarla por
  tu propio número o dejarla vacía.

## Recordatorios

- Después de un mensaje tuyo (inicial automático o manual), si el comprador no responde, MBot
  programa un recordatorio aleatorio entre **2 y 3 días** después.
- El recordatorio se envía solo a leads sin WhatsApp compartido. El mensaje se edita en
  **Recordatorios** y puede usar `{nombre}` y `{titulo}`.
- Si el comprador responde al recordatorio, el chat pasa a la bandeja como borrador manual.
- Si no responde en los **2 días** posteriores al recordatorio, el lead se marca como
  **Descartado**. Si el comprador escribe más tarde, el chat vuelve a la bandeja.
- Los recordatorios se envían cuando el bot está escaneando. Si el bot estaba apagado o pausado
  cuando venció la hora, se envían al reactivarlo (no se pierden).
- Los leads descartados no se borran; se pueden ver en la sección **Recordatorios**. Un mensaje
  nuevo del comprador los reabre.
- La ventana de 2-3 días se aplica al programar el recordatorio; si el bot no estaba activo, el
  envío puede retrasarse respecto a esa fecha.

## Cómo detecta los chats no leídos

La pestaña general "Unread" de Messenger **no incluye** los chats que están en la carpeta
Marketplace; por eso MBot trabaja directamente dentro de esa carpeta:

1. Al pulsar **Escanear**, abre la lista de chats y hace clic en la carpeta **Marketplace**.
2. Busca las filas que tienen el indicador accesible **"Unread message:"**.
3. La lista está ordenada por actividad reciente. MBot lee la etiqueta de tiempo de cada fila y
   se detiene en cuanto encuentra una de más de 3 días. La búsqueda completa revisa ese rango
   (puede tardar bastante menos que antes); después vigila la parte superior cada pocos segundos.
   La búsqueda completa se repite cada 6 horas mientras el escaneo esté activo.
4. Al abrir un chat para leer su historial, Messenger lo marca como leído. La interfaz te avisa
   de esto.
5. Se ignoran los mensajes automáticos de seguridad de Facebook ("If you plan to meetup…"),
   los avisos del tipo "Jose started this chat" y los recordatorios de Messenger como
   "José is waiting for your response.".
6. Los borradores pendientes ya no bloquean la búsqueda completa.

Si la interfaz de Facebook no está en inglés, los textos accesibles de los mensajes pueden cambiar
y la extracción puede fallar. Esta versión está pensada para la interfaz en inglés.

## Envíos y archivos

- Los productos se guardan en `data/mbot.db` y los archivos en `data/media/`. El antiguo
  `data/products.yaml` solo se usa como semilla la primera vez.
- Las imágenes/videos se envían antes del texto cuando ambos están presentes. Si solo hay texto,
  se envía el texto; si solo hay archivos, se envían los archivos.
- Los mensajes se escriben de forma pausada y se envían con el botón propio de Messenger.
- Messenger suele aceptar adjuntos de hasta ~25 MB; los archivos más pesados pueden fallar.
- El envío de un mensaje que incluye archivos y texto espera unos 10 segundos entre ambos. Esto
  también aplica si apruebas manualmente un borrador con archivos.
- Si un producto está marcado como **Vendido**, no se envía el mensaje inicial automático; el
  primer contacto queda en la bandeja con el mensaje de vendido sugerido.

## Qué datos se tocan y qué no

- No hay conexión con servidores de MBot. La interfaz escucha solo en `127.0.0.1`.
- No se envía nada a una IA externa; las respuestas salen de tus plantillas.
- Solo se responden conversaciones nuevas o con mensajes no leídos de la carpeta Marketplace.
  MBot no inicia conversaciones con desconocidos ni escribe a chats que no estén en esa carpeta.
- MBot no hace nada al arrancar: no abre Firefox ni escanea hasta que pulsas **Escanear** o
  apruebas un envío. Una vez activado el escaneo, el mensaje inicial de los productos que lo
  tengan activado y los recordatorios se envían solos.
- MBot no elimina chats, no borra mensajes de Messenger y no cambia el estado de tus productos.

## Coste

Cero costes recurrentes: no hay suscripciones, hosting ni API de pago. Lo único que consume es tu
PC mientras la app está abierta. Si en el futuro quieres respuestas generadas por IA, habría que
añadir una API opcional y ahí sí se pagaría por uso; esta versión no lo hace.

## Avisos y limitaciones

- Esto es automatización del navegador, **no una API oficial de Meta**. Automatizar respuestas y
  mensajes puede infringir los términos de Facebook y exponer tu cuenta a restricciones. Úsalo
  bajo tu responsabilidad; no lo uses para spam ni mensajes masivos.
- No uses la ventana de Firefox de automatización mientras MBot está trabajando: el bot la mueve,
  hace clic y cambia de chat.
- La lista de chats cambia con frecuencia cuando Facebook actualiza su interfaz; si deja de
  funcionar, habrá que ajustar los selectores de `src/mbot/automation.py`.
- Abrir un chat desde MBot lo marca como leído en Messenger.
- No ejecutes dos copias de MBot a la vez con el mismo perfil de Firefox.
- Si cierras la app justo después de que MBot abra un chat, puede que ese contacto se haya marcado
  como leído sin crear el borrador. Revisa los últimos chats si eso ocurre.
- El uso de `scripts/launch_firefox.bat` es opcional; MBot lanza Firefox por su cuenta con el
  perfil `firefox-marionette-profile`.

## Archivos importantes

| Archivo | Para qué sirve |
| --- | --- |
| `run_copilot.bat` | Inicio rápido en Windows |
| `src/main.py` | Arranque de la interfaz y del worker |
| `src/mbot/automation.py` | Selenium, detección de no leídos, lectura, envío y WhatsApp |
| `src/mbot/worker.py` | Escaneo, envío automático, aprobaciones y recordatorios |
| `src/mbot/web.py` | Interfaz Flask y API local |
| `src/mbot/db.py` | SQLite, migraciones y lógica de borradores/leads |
| `src/mbot/products.py` | Coincidencia de productos y plantillas |
| `src/mbot/phones.py` | Detección y normalización de móviles venezolanos |
| `data/mbot.db` | Base de datos local (no se sube a Git) |
| `data/media/` | Imágenes y videos subidos (no se sube a Git) |
| `data/mbot.log` | Registro de actividad local |

## Problemas frecuentes

- **No aparecen borradores**: comprueba que pulsaste **Escanear**, que el worker no está detenido
  y que Firefox tiene la sesión iniciada. Revisa `data/mbot.log`.
- **El mensaje inicial no se envía solo**: confirma que el producto está **Disponible**, que la
  casilla de envío automático está activada, que tiene **Mensaje inicial** y que el chat es nuevo.
  Revisa la **Bandeja**: si quedó un borrador manual, el chat no se volverá a automatizar.
- **Se me confunde el producto 4 en 1 con el 5 en 1**: crea un producto por variante, escribe el
  número en el título o en las palabras clave y activa el envío automático solo en los que
  correspondan.
- **No aparece el botón de WhatsApp**: el número debe tener un prefijo móvil venezolano válido.
  El botón se muestra en los borradores nuevos; si el número llegó en un mensaje anterior y el
  borrador ya tenía teléfono guardado, aparecerá en el siguiente borrador.
- **Un borrador dice "No se pudo completar el mensaje inicial automático"**: revisa el chat en
  Messenger, corrige lo que haga falta (sesión, archivo, texto) y vuelve a aprobar el borrador.
- **"Inicia sesión en Facebook..."**: inicia sesión en la ventana de Firefox de MBot; no en tu
  Firefox normal.
- **"Messenger pide tu PIN de cifrado..."**: escríbelo en esa ventana y el bot continuará.
- **"No se pudo abrir la carpeta Marketplace"**: revisa que la ventana de Firefox esté en Mensajes
  y que la interfaz esté en inglés. Si sigue fallando, revisa `data/mbot.log`.
- **No arranca el puerto 8765**: es probable que ya haya otra instancia abierta. Ciérrala o usa
  `--port 8766`.

## Historial

La versión anterior (respuestas automáticas por plantilla en YAML con Selenium y Firefox) quedó
reemplazada por este copiloto. El historial del repositorio conserva esa versión si quieres
consultarla.
