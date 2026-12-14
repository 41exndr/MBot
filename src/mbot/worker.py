"""Worker en segundo plano: escanea Marketplace, envía lo configurado y recuerda."""
from __future__ import annotations

import json
import logging
import math
import random
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import config, db, phones, products
from .automation import (
    AutomationError,
    CheckpointDetected,
    ManualActionRequired,
    MessengerAutomation,
    NeedsLogin,
    SendError,
    ThreadChanged,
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
        self._active = False
        self._scan_enabled = False
        self._force_deep_scan = False
        self._status: dict = {
            "state": "inactive",
            "message": "Detenido. Pulsa Escanear para iniciar.",
            "last_error": None,
            "last_scan_at": None,
            "last_send_at": None,
        }
        self._failed_until: dict[str, float] = {}
        self._unread_queue: list[dict] = []
        self._next_quick_at = 0.0
        self._outbound_ready_at = 0.0

    # ------------------------------------------------------------------
    # Estado y control
    # ------------------------------------------------------------------

    def get_status(self) -> dict:
        with self._lock:
            status = dict(self._status)
        status["active"] = self._active
        status["scanning"] = self._scan_enabled
        return status

    def activate(self, *, scan: bool = False) -> None:
        """Autoriza el uso de Firefox. Con scan=True también activa el escaneo."""
        was_active = self._active
        self._active = True
        if scan:
            self._scan_enabled = True
            self._force_deep_scan = True
        if not was_active:
            self._set_status(
                "connecting",
                "Iniciando Firefox para escanear…"
                if scan
                else "Iniciando Firefox para enviar…",
            )
        self._wake_event.set()

    def set_scan_enabled(self, enabled: bool) -> None:
        if enabled:
            self.activate(scan=True)
            return
        self._scan_enabled = False
        self._wake_event.set()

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
        deadline = time.time() + seconds
        while not self._stop_event.is_set():
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            if self._wake_event.wait(min(remaining, 0.5)):
                break
        self._wake_event.clear()

    def _wait_for_outbound_gate(self) -> None:
        while not self._stop_event.is_set():
            remaining = self._outbound_ready_at - time.time()
            if remaining <= 0:
                break
            self._set_status(
                "waiting",
                f"Esperando {max(1, int(math.ceil(remaining)))} s antes del siguiente chat…",
            )
            self._stop_event.wait(min(1.0, remaining))
        if self._outbound_ready_at <= time.time():
            self._outbound_ready_at = 0.0

    def _mark_outbound(self) -> None:
        self._outbound_ready_at = time.time() + random.uniform(
            config.OUTBOUND_GAP_MIN_SECONDS, config.OUTBOUND_GAP_MAX_SECONDS
        )

    def _iso_after(self, *, days: float = 0, minutes: float = 0) -> str:
        when = datetime.now().astimezone() + timedelta(
            days=days, minutes=minutes
        )
        return when.isoformat(timespec="seconds")

    def _next_reminder_due_iso(self) -> str:
        days = random.uniform(config.REMINDER_MIN_DAYS, config.REMINDER_MAX_DAYS)
        return self._iso_after(days=days)

    def _discard_at_iso(self) -> str:
        return self._iso_after(days=config.REMINDER_DISCARD_DAYS)

    # ------------------------------------------------------------------
    # Bucle principal
    # ------------------------------------------------------------------

    def run(self) -> None:
        log.info("Worker iniciado")
        while not self._stop_event.is_set():
            try:
                if not self._active:
                    self._set_status("inactive", "Detenido. Pulsa Escanear para iniciar.")
                    self._sleep(1.0)
                    continue

                if self._outbound_ready_at > time.time():
                    self._wait_for_outbound_gate()
                    continue

                if self._process_next_queued():
                    # Si se envió algo, el tope de espera se aplica en la
                    # siguiente vuelta antes de tocar otro chat.
                    continue

                if not self._scan_enabled:
                    self._set_status(
                        "standby",
                        "Escaneo detenido. Los envíos aprobados siguen funcionando.",
                    )
                    self._sleep(1.0)
                    continue

                outcome = self._scan_next_unread()
                if outcome == "sent":
                    continue
                if outcome == "read":
                    self._sleep(config.CONVERSATION_GAP_SECONDS)
                    continue

                if self._process_due_reminders():
                    continue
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
            reply_text = (draft.get("reply_text") or "").strip()
            requested_ids = _load_json_list(draft.get("media_ids_json"))
            media_rows = {int(m["id"]): m for m in db.get_media_for_ids(requested_ids)}
            missing_ids = [mid for mid in requested_ids if int(mid) not in media_rows]
            if missing_ids:
                raise SendError(
                    "Falta algún archivo multimedia del borrador. Edítalo o quítalo antes de reintentar."
                )
            if not reply_text and not requested_ids:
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
            url = _url_from_href(href)
            self.automation.send_reply(
                href=href,
                url=url,
                text=reply_text,
                media_paths=media_paths,
                expected_contact=draft.get("buyer_name") or "",
                expected_listing=draft.get("listing_title") or "",
                expected_thread_id=_thread_id_from_href(href),
                media_to_text_delay=config.MEDIA_TO_TEXT_DELAY_SECONDS,
                media_first=True,
            )
        except SendError as exc:
            if exc.partial:
                self._mark_sent_draft(
                    draft,
                    warning=str(exc),
                    outbound_text=(draft.get("reply_text") or "").strip(),
                )
                self._mark_outbound()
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
            raise
        except Exception as exc:  # noqa: BLE001
            db.mark_draft_pending_error(draft_id, f"Error inesperado: {exc}")
            raise
        else:
            self._mark_sent_draft(
                draft,
                outbound_text=reply_text,
            )
            self._mark_outbound()
            log.info(
                "Respuesta enviada a %s (%s)",
                buyer,
                draft.get("listing_title") or "sin título",
            )
            self._set_status("connected", f"Respuesta enviada a {buyer}", sent=True)
            return True

    def _mark_sent_draft(
        self,
        draft: dict,
        *,
        warning: str | None = None,
        outbound_text: str,
    ) -> None:
        conversation = db.get_conversation(int(draft["conversation_id"])) or {}
        phone = conversation.get("phone") or draft.get("phone")
        reminder_due = None if phone else self._next_reminder_due_iso()
        db.mark_draft_sent(
            int(draft["id"]),
            warning,
            outbound_text=outbound_text,
            outbound_at=db.now_iso(),
            reminder_due_at=reminder_due,
        )

    # ------------------------------------------------------------------
    # Escaneo de no leídos
    # ------------------------------------------------------------------

    def _scan_next_unread(self) -> str:
        now = time.time()
        self._unread_queue = [
            thread
            for thread in self._unread_queue
            if thread.get("href")
            and self._failed_until.get(thread["href"], 0) <= now
        ]
        if not self._unread_queue:
            force_deep = self._force_deep_scan
            if not force_deep and now < self._next_quick_at:
                return "none"
            self._next_quick_at = now + config.QUICK_SCAN_INTERVAL
            last_deep = _to_float(db.get_meta("last_deep_scan_at"), 0.0)
            deep_scan = force_deep or now >= last_deep + config.DEEP_SCAN_INTERVAL
            try:
                if deep_scan:
                    self._force_deep_scan = False
                    self._set_status(
                        "scanning",
                        "Buscando chats no leídos en Marketplace "
                        f"(últimos {config.SCAN_MAX_AGE_DAYS} días)…",
                    )
                    started = time.time()
                    discovered = self.automation.discover_unread_threads()
                    db.set_meta("last_deep_scan_at", str(time.time()))
                    log.info(
                        "Búsqueda completa de Marketplace: %s no leídos en %.1fs "
                        "(límite %s días)",
                        len(discovered),
                        time.time() - started,
                        config.SCAN_MAX_AGE_DAYS,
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
                return "none"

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
                return "none"

        candidate = self._unread_queue.pop(0)
        href = candidate["href"]
        url = candidate.get("url") or _url_from_href(href)
        title = candidate.get("title") or href
        self._set_status("scanning", f"Leyendo chat de {title}…")
        try:
            snapshot = self.automation.read_thread(href, url)
        except (NeedsLogin, CheckpointDetected, ManualActionRequired):
            raise
        except AutomationError as exc:
            self._failed_until[href] = time.time() + config.THREAD_RETRY_COOLDOWN
            log.warning("No se pudo leer %s: %s", href, exc)
            try:
                self._create_unreadable_draft(candidate, exc)
                self._set_status(
                    "error",
                    "No se pudo leer un chat. Quedó un borrador de respaldo para revisarlo.",
                    error=str(exc),
                )
            except Exception:  # noqa: BLE001
                log.exception("Tampoco se pudo crear el borrador de respaldo para %s", href)
                self._set_status(
                    "error", f"No se pudo leer un chat: {exc}", error=str(exc)
                )
            return "read"

        sent = self._handle_snapshot(snapshot)
        return "sent" if sent else "read"

    def _create_unreadable_draft(self, candidate: dict, exc: Exception) -> int:
        """Conserva un lead cuyo chat no se pudo leer, para que no desaparezca."""
        href = candidate.get("href") or ""
        title = (candidate.get("title") or "").strip()
        contact_name, listing_title = _split_candidate_title(title)
        catalog = db.list_products(include_media=True)
        product = products.match_product(listing_title, [], catalog)
        product_id = int(product["id"]) if product else None
        conversation = db.get_or_create_conversation(
            thread_key=thread_key_from_href(href),
            href=href,
            contact_name=contact_name or title,
            listing_title=listing_title,
            product_id=product_id,
        )
        draft_id = db.create_draft_for_incoming(
            conversation_id=int(conversation["id"]),
            href=href,
            buyer_name=contact_name or title,
            listing_title=listing_title,
            product_id=product_id,
            last_incoming_text=(
                "No se pudo leer el mensaje automáticamente. "
                "Abre el chat en Messenger para verlo."
            ),
            fingerprint="",
            messages=[],
            reply_text="",
            media_ids=[],
            phone=conversation.get("phone"),
            error=(
                "MBot no pudo leer este chat: "
                f"{exc}. Puede haberse marcado como leído; revísalo en Messenger."
            ),
        )
        log.warning("Borrador de respaldo %s creado para el chat ilegible %s", draft_id, href)
        return draft_id

    def _handle_snapshot(self, snapshot) -> bool:
        # Solo hay algo que responder si el último mensaje del hilo es del comprador.
        last = snapshot.last_message
        if not last or last.get("outgoing"):
            self._set_status(
                "connected",
                "Chat revisado; no hay un mensaje nuevo del comprador.",
                scan=True,
            )
            return False

        incoming = snapshot.last_incoming
        if incoming is None or snapshot.fingerprint is None:
            self._set_status(
                "connected",
                "Chat revisado; no se encontró un mensaje entrante.",
                scan=True,
            )
            return False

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
        incoming_text = incoming.get("text") or ""

        if snapshot.fingerprint == conversation.get("last_incoming_fingerprint"):
            db.mark_conversation_seen(conversation["id"])
            self._set_status(
                "connected",
                f"El último mensaje de {snapshot.contact_name or 'este chat'} ya estaba procesado.",
                scan=True,
            )
            return False

        detected_phone = None
        for message in snapshot.messages:
            if message.get("outgoing"):
                continue
            found_phone = phones.extract_phone(message.get("text"))
            if found_phone:
                detected_phone = found_phone
        phone = detected_phone or conversation.get("phone")
        had_outgoing = any(bool(m.get("outgoing")) for m in snapshot.messages)
        is_first_contact = (
            conversation.get("lead_status") == "unknown"
            and not had_outgoing
            and not conversation.get("initial_sent_at")
            and not conversation.get("last_outgoing_at")
        )

        recent_messages = [
            {
                "sender": m.get("sender") or "",
                "text": m.get("text") or "",
                "outgoing": bool(m.get("outgoing")),
            }
            for m in snapshot.messages[-10:]
        ]

        initial_text, initial_media_ids = products.auto_initial_message(
            product, snapshot.contact_name
        )
        auto_eligible = (
            is_first_contact
            and snapshot.started_chat_seen
            and not phone
            and product is not None
            and bool(product.get("auto_initial_enabled"))
            and product.get("status") == "available"
            and bool(initial_text)
        )

        if auto_eligible:
            return self._send_auto_initial(
                snapshot=snapshot,
                conversation=conversation,
                incoming_text=incoming_text,
                product=product,
                product_id=product_id,
                initial_text=initial_text,
                initial_media_ids=initial_media_ids,
                recent_messages=recent_messages,
            )

        reply_text = ""
        if is_first_contact and product and product.get("status") == "sold":
            reply_text = products.sold_suggestion(product, snapshot.contact_name)
        elif phones.phone_requested(incoming_text):
            template = (
                db.get_meta("phone_request_reply", config.DEFAULT_PHONE_REQUEST_REPLY)
                or ""
            ).strip()
            if template:
                reply_text = products.render_message(
                    template, product, snapshot.contact_name
                ).strip()

        draft_id = self._create_manual_draft(
            snapshot=snapshot,
            conversation=conversation,
            incoming_text=incoming_text,
            product_id=product_id,
            messages=recent_messages,
            reply_text=reply_text,
            media_ids=[],
            phone=phone,
        )
        match_label = (
            f" · {product['title']}" if product else " · producto no reconocido"
        )
        if is_first_contact:
            log.info(
                "Borrador %s creado para %s%s (chat nuevo sin envío automático)",
                draft_id,
                snapshot.contact_name or "comprador",
                match_label,
            )
            self._set_status(
                "connected",
                f"Chat nuevo de {snapshot.contact_name or 'un comprador'} sin envío "
                "automático. Quedó un borrador en la bandeja.",
                scan=True,
            )
        else:
            log.info(
                "Borrador %s creado para %s%s",
                draft_id,
                snapshot.contact_name or "comprador",
                match_label,
            )
            self._set_status(
                "connected",
                f"Nuevo borrador para {snapshot.contact_name or 'un comprador'}. "
                "Revísalo antes de enviar.",
                scan=True,
            )
        return False

    def _send_auto_initial(
        self,
        *,
        snapshot,
        conversation: dict,
        incoming_text: str,
        product: dict,
        product_id: int | None,
        initial_text: str,
        initial_media_ids: list[int],
        recent_messages: list[dict],
    ) -> bool:
        buyer = snapshot.contact_name or "comprador"
        self._set_status(
            "sending",
            f"Enviando mensaje inicial a {buyer} (foto y luego mensaje)…",
        )
        try:
            media_paths = self._media_paths(initial_media_ids)
            self.automation.send_reply(
                href=snapshot.href,
                url=_url_from_href(snapshot.href),
                text=initial_text,
                media_paths=media_paths,
                expected_contact=snapshot.contact_name,
                expected_listing=snapshot.listing_title,
                expected_thread_id=_thread_id_from_href(snapshot.href),
                media_to_text_delay=config.MEDIA_TO_TEXT_DELAY_SECONDS,
                media_first=True,
            )
        except SendError as exc:
            partial = bool(exc.partial)
            media_ids_for_draft = [] if partial else initial_media_ids
            self._create_manual_draft(
                snapshot=snapshot,
                conversation=conversation,
                incoming_text=incoming_text,
                product_id=product_id,
                messages=recent_messages,
                reply_text=initial_text,
                media_ids=media_ids_for_draft,
                phone=None,
                error=(
                    "No se pudo completar el mensaje inicial automático: "
                    f"{exc}. Revisa el chat antes de reintentar."
                ),
            )
            log.warning("Fallo el mensaje inicial automático para %s: %s", buyer, exc)
            if partial:
                self._mark_outbound()
            self._set_status(
                "error",
                f"El mensaje inicial para {buyer} no se completó. Quedó un borrador para revisarlo.",
                error=str(exc),
                scan=True,
            )
            return partial
        except (NeedsLogin, CheckpointDetected, ManualActionRequired) as exc:
            self._create_manual_draft(
                snapshot=snapshot,
                conversation=conversation,
                incoming_text=incoming_text,
                product_id=product_id,
                messages=recent_messages,
                reply_text=initial_text,
                media_ids=initial_media_ids,
                phone=None,
                error=(
                    "No se pudo enviar el mensaje inicial automático: "
                    f"{exc}. Inicia sesión en Firefox y revisa el borrador."
                ),
            )
            raise
        except AutomationError as exc:
            self._create_manual_draft(
                snapshot=snapshot,
                conversation=conversation,
                incoming_text=incoming_text,
                product_id=product_id,
                messages=recent_messages,
                reply_text=initial_text,
                media_ids=initial_media_ids,
                phone=None,
                error=(
                    "No se pudo enviar el mensaje inicial automático: "
                    f"{exc}. Revisa el borrador y el chat."
                ),
            )
            raise
        except Exception as exc:  # noqa: BLE001
            self._create_manual_draft(
                snapshot=snapshot,
                conversation=conversation,
                incoming_text=incoming_text,
                product_id=product_id,
                messages=recent_messages,
                reply_text=initial_text,
                media_ids=initial_media_ids,
                phone=None,
                error=(
                    "Error inesperado al enviar el mensaje inicial automático: "
                    f"{exc}. Revisa el borrador y el chat."
                ),
            )
            raise
        else:
            sent_at = db.now_iso()
            reminder_due = self._next_reminder_due_iso()
            db.record_auto_initial_sent(
                conversation_id=int(conversation["id"]),
                fingerprint=snapshot.fingerprint or "",
                last_incoming_text=incoming_text,
                product_id=product_id,
                last_outgoing_text=initial_text,
                reminder_due_at=reminder_due,
                sent_at=sent_at,
            )
            self._mark_outbound()
            log.info(
                "Mensaje inicial automático enviado a %s · %s",
                buyer,
                product.get("title") or "producto",
            )
            self._set_status(
                "connected",
                f"Mensaje inicial enviado a {buyer}.",
                sent=True,
                scan=True,
            )
            return True

    def _media_paths(self, media_ids: list[int]) -> list[Path]:
        rows = {int(m["id"]): m for m in db.get_media_for_ids(media_ids)}
        paths: list[Path] = []
        for mid in media_ids:
            media = rows.get(int(mid))
            if not media:
                raise SendError(
                    "Falta algún archivo multimedia del producto. Revisa el producto antes de reintentar."
                )
            path = config.MEDIA_DIR / media["filename"]
            if not path.exists():
                raise SendError(
                    f"No se encontró el archivo {media['original_name']} en la carpeta de medios."
                )
            paths.append(path)
        return paths

    def _create_manual_draft(
        self,
        *,
        snapshot,
        conversation: dict,
        incoming_text: str,
        product_id: int | None,
        messages: list[dict],
        reply_text: str,
        media_ids: list[int],
        phone: str | None,
        error: str | None = None,
    ) -> int:
        return db.create_draft_for_incoming(
            conversation_id=int(conversation["id"]),
            href=snapshot.href,
            buyer_name=snapshot.contact_name,
            listing_title=snapshot.listing_title,
            product_id=product_id,
            last_incoming_text=incoming_text,
            fingerprint=snapshot.fingerprint or "",
            messages=messages,
            reply_text=reply_text,
            media_ids=media_ids,
            phone=phone,
            error=error,
        )

    # ------------------------------------------------------------------
    # Recordatorios
    # ------------------------------------------------------------------

    def _process_due_reminders(self) -> bool:
        discarded = db.discard_overdue_reminders()
        if discarded:
            log.info("Leads descartados tras recordatorio sin respuesta: %s", discarded)

        due = db.due_reminder_conversations(limit=1)
        if not due:
            return False

        conversation = due[0]
        conversation_id = int(conversation["id"])
        contact = conversation.get("contact_name") or ""
        href = conversation.get("href") or ""
        url = _url_from_href(href)
        self._set_status(
            "scanning",
            f"Revisando recordatorio para {contact or 'un comprador'}…",
            scan=True,
        )

        try:
            snapshot = self.automation.read_thread(href, url)
        except (NeedsLogin, CheckpointDetected, ManualActionRequired):
            raise
        except AutomationError as exc:
            db.reschedule_reminder(
                conversation_id, due_at=self._iso_after(minutes=60)
            )
            log.warning("No se pudo leer para recordatorio a %s: %s", contact, exc)
            self._set_status(
                "error",
                f"No se pudo revisar un recordatorio: {exc}",
                error=str(exc),
            )
            return False

        if snapshot.last_message is None or not snapshot.last_message.get("outgoing"):
            # El comprador respondió antes de que se enviara el recordatorio.
            log.info("El comprador %s respondió antes del recordatorio.", contact or "")
            self._handle_snapshot(snapshot)
            return False

        template = (
            db.get_meta("reminder_message", config.DEFAULT_REMINDER_MESSAGE) or ""
        ).strip()
        product = (
            db.get_product(int(conversation["product_id"]))
            if conversation.get("product_id")
            else None
        )
        reminder_text = products.render_message(template, product, contact).strip()
        if not reminder_text:
            db.reschedule_reminder(
                conversation_id, due_at=self._iso_after(minutes=60)
            )
            log.warning("El mensaje de recordatorio está vacío; se pospone.")
            self._set_status(
                "error",
                "El mensaje de recordatorio está vacío. Edítalo en Recordatorios.",
                error="Mensaje de recordatorio vacío",
            )
            return False

        try:
            self.automation.send_reply(
                href=href,
                url=url,
                text=reminder_text,
                media_paths=[],
                expected_contact=contact,
                expected_listing=conversation.get("listing_title") or "",
                expected_thread_id=_thread_id_from_href(href),
                media_to_text_delay=0.0,
                require_last_outgoing=True,
            )
        except ThreadChanged as exc:
            if exc.snapshot is not None:
                self._handle_snapshot(exc.snapshot)
            else:
                db.reschedule_reminder(
                    conversation_id, due_at=self._iso_after(minutes=30)
                )
            log.info(
                "Se canceló el recordatorio para %s porque el chat cambió.", contact or ""
            )
            return False
        except SendError as exc:
            if exc.partial:
                sent_at = db.now_iso()
                db.mark_reminder_sent(
                    conversation_id,
                    text=reminder_text,
                    sent_at=sent_at,
                    discard_at=self._discard_at_iso(),
                )
                self._mark_outbound()
                log.warning("Recordatorio parcial para %s: %s", contact, exc)
                self._set_status(
                    "connected",
                    f"Recordatorio con advertencia para {contact}. Revisa el chat.",
                    error=str(exc),
                    sent=True,
                )
                return True
            db.reschedule_reminder(
                conversation_id, due_at=self._iso_after(minutes=60)
            )
            log.warning("No se pudo enviar el recordatorio a %s: %s", contact, exc)
            self._set_status(
                "error",
                f"No se pudo enviar el recordatorio a {contact}: {exc}",
                error=str(exc),
            )
            return False
        except (NeedsLogin, CheckpointDetected, ManualActionRequired):
            raise
        except AutomationError as exc:
            db.reschedule_reminder(
                conversation_id, due_at=self._iso_after(minutes=60)
            )
            log.warning("Error al enviar recordatorio a %s: %s", contact, exc)
            self._set_status(
                "error",
                f"No se pudo enviar el recordatorio a {contact}: {exc}",
                error=str(exc),
            )
            return False
        else:
            sent_at = db.now_iso()
            db.mark_reminder_sent(
                conversation_id,
                text=reminder_text,
                sent_at=sent_at,
                discard_at=self._discard_at_iso(),
            )
            self._mark_outbound()
            log.info("Recordatorio enviado a %s.", contact or "comprador")
            self._set_status(
                "connected",
                f"Recordatorio enviado a {contact or 'un comprador'}.",
                sent=True,
                scan=True,
            )
            return True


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


_CANDIDATE_SEP_RE = re.compile(r"\s+[·•]\s+")


def _split_candidate_title(title: str) -> tuple[str, str]:
    normalized = re.sub(r"\s+", " ", title or "").strip()
    parts = _CANDIDATE_SEP_RE.split(normalized, maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return normalized, ""


def _url_from_href(href: str) -> str:
    return href if href.startswith("http") else config.FACEBOOK_URL + href
