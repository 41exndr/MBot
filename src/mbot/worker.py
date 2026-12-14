"""Worker en segundo plano: lee chats no leídos y envía solo lo aprobado."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

from . import config, db, products
from .automation import (
    AutomationError,
    CheckpointDetected,
    ManualActionRequired,
    MessengerAutomation,
    NeedsLogin,
    SendError,
    thread_key_from_href,
)

log = logging.getLogger(__name__)


class Worker(threading.Thread):
    def __init__(
        self,
        automation: MessengerAutomation | None = None,
        *,
        auto_launch: bool = True,
    ) -> None:
        super().__init__(name="mbot-worker", daemon=True)
        self.automation = automation or MessengerAutomation(auto_launch=auto_launch)
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lock = threading.Lock()
        self._paused = False
        self._status: dict = {
            "state": "starting",
            "message": "Iniciando…",
            "last_error": None,
            "last_scan_at": None,
            "last_send_at": None,
        }
        self._failed_until: dict[str, float] = {}
        self._unread_queue: list[dict] = []
        self._next_quick_at = 0.0

    # ------------------------------------------------------------------
    # Estado y control
    # ------------------------------------------------------------------

    def get_status(self) -> dict:
        with self._lock:
            status = dict(self._status)
        status["paused"] = self._paused
        return status

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        self._wake_event.set()

    def toggle_paused(self) -> bool:
        self.set_paused(not self._paused)
        return self._paused

    def notify(self) -> None:
        """Despierta al worker (por ejemplo, tras aprobar un borrador)."""
        self._wake_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()

    def _set_status(
        self,
        state: str,
        message: str,
        *,
        error: str | None = None,
        scan: bool = False,
        sent: bool = False,
    ) -> None:
        with self._lock:
            self._status["state"] = state
            self._status["message"] = message
            self._status["last_error"] = error
            if scan:
                self._status["last_scan_at"] = db.now_iso()
            if sent:
                self._status["last_send_at"] = db.now_iso()

    def _sleep(self, seconds: float) -> None:
        self._wake_event.wait(seconds)
        self._wake_event.clear()

    # ------------------------------------------------------------------
    # Bucle principal
    # ------------------------------------------------------------------

    def run(self) -> None:
        log.info("Worker iniciado")
        self._set_status("connecting", "Conectando con Firefox…")
        while not self._stop_event.is_set():
            try:
                if self._process_next_queued():
                    # Si acabamos de enviar algo, miramos si hay más aprobados.
                    continue
                if self._paused:
                    self._sleep(1.0)
                    continue
                if self._scan_next_unread():
                    self._sleep(config.CONVERSATION_GAP_SECONDS)
                else:
                    self._sleep(config.POLL_SECONDS)
            except NeedsLogin as exc:
                self._set_status("needs_login", str(exc), error=str(exc))
                self._sleep(4.0)
            except CheckpointDetected as exc:
                self._set_status("checkpoint", str(exc), error=str(exc))
                self._sleep(6.0)
            except ManualActionRequired as exc:
                self._set_status("needs_pin", str(exc), error=str(exc))
                self._sleep(5.0)
            except AutomationError as exc:
                log.warning("Error de automatización: %s", exc)
                self._set_status("error", str(exc), error=str(exc))
                self._sleep(5.0)
            except Exception as exc:  # noqa: BLE001 - el worker no debe morir
                log.exception("Error inesperado en el worker")
                self._set_status("error", f"Error inesperado: {exc}", error=str(exc))
                self._sleep(5.0)
        log.info("Worker detenido")

    # ------------------------------------------------------------------
    # Envíos aprobados
    # ------------------------------------------------------------------

    def _process_next_queued(self) -> bool:
        draft = db.claim_next_queued_draft()
        if not draft:
            return False
        draft_id = int(draft["id"])
        buyer = draft.get("buyer_name") or "comprador"
        self._set_status("sending", f"Enviando respuesta a {buyer}…")
        try:
            reply_text = draft.get("reply_text") or ""
            requested_ids = _load_json_list(draft.get("media_ids_json"))
            media_rows = {int(m["id"]): m for m in db.get_media_for_ids(requested_ids)}
            missing_ids = [mid for mid in requested_ids if int(mid) not in media_rows]
            if missing_ids:
                raise SendError(
                    "Falta algún archivo multimedia del borrador. Edítalo o quítalo antes de reintentar."
                )
            if not reply_text.strip() and not requested_ids:
                raise SendError("El borrador está vacío: no tiene mensaje ni archivos.")

            media_paths: list[Path] = []
            for mid in requested_ids:
                media = media_rows[int(mid)]
                path = config.MEDIA_DIR / media["filename"]
                if not path.exists():
                    raise SendError(
                        f"No se encontró el archivo {media['original_name']} en la carpeta de medios."
                    )
                media_paths.append(path)

            href = draft.get("href") or ""
            url = href if href.startswith("http") else config.FACEBOOK_URL + href
            self.automation.send_reply(
                href=href,
                url=url,
                text=reply_text,
                media_paths=media_paths,
                expected_contact=draft.get("buyer_name") or "",
                expected_listing=draft.get("listing_title") or "",
                expected_thread_id=_thread_id_from_href(href),
            )
        except SendError as exc:
            if exc.partial:
                db.mark_draft_sent(draft_id, warning=str(exc))
                log.warning("Envío parcial para %s: %s", buyer, exc)
                self._set_status(
                    "connected",
                    f"Envío con advertencia para {buyer}. Revisa el chat.",
                    error=str(exc),
                    sent=True,
                )
                return True
            db.mark_draft_pending_error(draft_id, str(exc))
            raise
        except (NeedsLogin, CheckpointDetected, ManualActionRequired) as exc:
            db.mark_draft_pending_error(draft_id, str(exc))
            raise
        except AutomationError as exc:
            db.mark_draft_pending_error(draft_id, str(exc))
            log.warning("No se pudo enviar a %s: %s", buyer, exc)
            self._set_status(
                "error",
                f"No se pudo enviar a {buyer}: {exc}",
                error=str(exc),
            )
            return True
        except Exception as exc:  # noqa: BLE001
            db.mark_draft_pending_error(draft_id, f"Error inesperado: {exc}")
            raise
        else:
            db.mark_draft_sent(draft_id)
            log.info("Respuesta enviada a %s (%s)", buyer, draft.get("listing_title") or "sin título")
            self._set_status("connected", f"Respuesta enviada a {buyer}", sent=True)
            return True

    # ------------------------------------------------------------------
    # Escaneo de no leídos
    # ------------------------------------------------------------------

    def _scan_next_unread(self) -> bool:
        now = time.time()
        self._unread_queue = [
            thread
            for thread in self._unread_queue
            if thread.get("href")
            and self._failed_until.get(thread["href"], 0) <= now
        ]
        if not self._unread_queue:
            if now < self._next_quick_at:
                return False
            self._next_quick_at = now + config.QUICK_SCAN_INTERVAL
            last_deep = _to_float(db.get_meta("last_deep_scan_at"), 0.0)
            deep_due = now >= last_deep + config.DEEP_SCAN_INTERVAL
            deep_scan = False
            try:
                # La búsqueda completa tarda más. Solo la hacemos si no hay
                # borradores esperando aprobación, para no retrasar envíos.
                if deep_due and not db.has_pending_drafts():
                    self._set_status("scanning", "Buscando chats no leídos en Marketplace…")
                    started = time.time()
                    discovered = self.automation.discover_unread_threads()
                    db.set_meta("last_deep_scan_at", str(time.time()))
                    deep_scan = True
                    log.info(
                        "Búsqueda completa de Marketplace: %s no leídos en %.1fs",
                        len(discovered),
                        time.time() - started,
                    )
                else:
                    discovered = self.automation.check_unread_top()
            except (NeedsLogin, CheckpointDetected, ManualActionRequired):
                raise
            except AutomationError as exc:
                self._next_quick_at = time.time() + 15.0
                log.warning("No se pudo recorrer la carpeta Marketplace: %s", exc)
                self._set_status(
                    "error",
                    f"No se pudo buscar chats no leídos: {exc}",
                    error=str(exc),
                )
                return False

            now = time.time()
            self._unread_queue = [
                thread
                for thread in discovered
                if thread.get("href")
                and self._failed_until.get(thread["href"], 0) <= now
            ]
            if self._unread_queue:
                log.info(
                    "Encontrados %s chats no leídos en Marketplace%s",
                    len(self._unread_queue),
                    " (búsqueda completa)" if deep_scan else "",
                )
            else:
                self._set_status("connected", "Sin chats no leídos. Vigilando…")
                return False

        candidate = self._unread_queue.pop(0)
        href = candidate["href"]
        url = candidate.get("url") or (
            href if href.startswith("http") else config.FACEBOOK_URL + href
        )
        title = candidate.get("title") or href
        self._set_status("scanning", f"Leyendo chat de {title}…")
        try:
            snapshot = self.automation.read_thread(href, url)
        except (NeedsLogin, CheckpointDetected, ManualActionRequired):
            raise
        except AutomationError as exc:
            self._failed_until[href] = time.time() + config.THREAD_RETRY_COOLDOWN
            log.warning("No se pudo leer %s: %s", href, exc)
            self._set_status("error", f"No se pudo leer un chat: {exc}", error=str(exc))
            return True

        self._handle_snapshot(snapshot)
        return True

    def _handle_snapshot(self, snapshot) -> None:
        # Solo hay algo que responder si el último mensaje del hilo es del comprador.
        last = snapshot.last_message
        if not last or last.get("outgoing"):
            self._set_status(
                "connected",
                "Chat revisado; no hay un mensaje nuevo del comprador.",
                scan=True,
            )
            return

        incoming = snapshot.last_incoming
        if incoming is None or snapshot.fingerprint is None:
            self._set_status(
                "connected",
                "Chat revisado; no se encontró un mensaje entrante.",
                scan=True,
            )
            return

        thread_key = thread_key_from_href(snapshot.href)
        catalog = db.list_products(include_media=True)
        product = products.match_product(
            snapshot.listing_title, snapshot.messages, catalog
        )
        product_id = int(product["id"]) if product else None
        conversation = db.get_or_create_conversation(
            thread_key=thread_key,
            href=snapshot.href,
            contact_name=snapshot.contact_name,
            listing_title=snapshot.listing_title,
            product_id=product_id,
        )
        if snapshot.fingerprint == conversation.get("last_incoming_fingerprint"):
            db.mark_conversation_seen(conversation["id"])
            self._set_status(
                "connected",
                f"El último mensaje de {snapshot.contact_name or 'este chat'} ya estaba procesado.",
                scan=True,
            )
            return

        reply_text, media_ids = products.suggested_reply(
            product, snapshot.contact_name
        )
        recent_messages = [
            {
                "sender": m.get("sender") or "",
                "text": m.get("text") or "",
                "outgoing": bool(m.get("outgoing")),
            }
            for m in snapshot.messages[-10:]
        ]
        draft_id = db.create_draft_for_incoming(
            conversation_id=conversation["id"],
            href=snapshot.href,
            buyer_name=snapshot.contact_name,
            listing_title=snapshot.listing_title,
            product_id=product_id,
            last_incoming_text=incoming.get("text") or "",
            fingerprint=snapshot.fingerprint,
            messages=recent_messages,
            reply_text=reply_text,
            media_ids=media_ids,
        )
        match_label = (
            f" · {product['title']}" if product else " · producto no reconocido"
        )
        log.info(
            "Borrador %s creado para %s%s",
            draft_id,
            snapshot.contact_name or "comprador",
            match_label,
        )
        self._set_status(
            "connected",
            f"Nuevo borrador para {snapshot.contact_name or 'un comprador'}. Revísalo antes de enviar.",
            scan=True,
        )


def _load_json_list(raw: str | None) -> list[int]:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(value, list):
        return []
    result: list[int] = []
    for item in value:
        try:
            result.append(int(item))
        except (TypeError, ValueError):
            continue
    return result


def _thread_id_from_href(href: str) -> str:
    match = re.search(r"/t/(\d+)", href or "")
    return match.group(1) if match else ""


def _to_float(raw: str | None, default: float) -> float:
    try:
        return float(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        return default
