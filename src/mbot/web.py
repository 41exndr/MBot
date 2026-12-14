"""Interfaz web local de MBot (Flask)."""
from __future__ import annotations

import json
import secrets
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from werkzeug.exceptions import RequestEntityTooLarge

from . import config, db, phones

PRODUCT_STATUS_LABELS = {
    "available": "Disponible",
    "reserved": "Reservado",
    "sold": "Vendido",
}

def create_app(worker=None) -> Flask:
    app = Flask(__name__)
    app.secret_key = secrets.token_hex(24)
    app.config["MAX_CONTENT_LENGTH"] = config.MAX_REQUEST_BYTES
    app.json.ensure_ascii = False
    app.extensions["mbot_worker"] = worker
    app.jinja_env.filters["money"] = _num_text
    app.jinja_env.filters["friendly_time"] = _friendly_time

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        return {
            "product_status_labels": PRODUCT_STATUS_LABELS,
            "app_version": "2.1",
        }

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------

    def media_url(filename: str) -> str:
        return url_for("media_file", filename=filename)

    def decorate_media(media: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for item in media:
            item["url"] = media_url(item["filename"])
        return media

    def decorate_products(products: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for product in products:
            product["media"] = decorate_media(product.get("media") or [])
            product["status_label"] = PRODUCT_STATUS_LABELS.get(
                product.get("status") or "available", "Disponible"
            )
        return products

    def parse_price(raw: str) -> float | None:
        value = (raw or "").strip().replace("$", "").replace(" ", "")
        if not value:
            return None
        value = value.replace(",", ".")
        number = float(value)
        if number < 0:
            raise ValueError("El precio no puede ser negativo")
        return number

    def save_upload(product_id: int, file_storage, errors: list[str]) -> None:
        original = (file_storage.filename or "").strip()
        if not original:
            return
        ext = Path(original).suffix.lower()
        if ext not in config.ALLOWED_MEDIA_EXTS:
            errors.append(
                f"«{original}»: formato no permitido. Usa imágenes (jpg, png, webp, gif) o videos (mp4, mov, webm, 3gp)."
            )
            return
        kind = "image" if ext in config.IMAGE_EXTS else "video"
        stored_name = f"{uuid.uuid4().hex}{ext}"
        destination = config.MEDIA_DIR / stored_name
        try:
            file_storage.save(destination)
        except OSError as exc:
            errors.append(f"«{original}»: no se pudo guardar ({exc}).")
            return
        size = destination.stat().st_size
        if size > config.MAX_UPLOAD_BYTES:
            destination.unlink(missing_ok=True)
            limit_mb = config.MAX_UPLOAD_BYTES // (1024 * 1024)
            errors.append(f"«{original}»: supera el límite de {limit_mb} MB.")
            return
        if size == 0:
            destination.unlink(missing_ok=True)
            errors.append(f"«{original}»: el archivo está vacío.")
            return
        db.add_product_media(product_id, stored_name, original[:255], kind)

    def render_product_form(
        *,
        product_id: int | None,
        form_data: dict[str, Any],
        media: list[dict[str, Any]],
        errors: list[str] | None = None,
    ) -> str:
        return render_template(
            "product_form.html",
            active="products",
            product_id=product_id,
            form=form_data,
            media=decorate_media(media),
            errors=errors or [],
        )

    def parse_product_form() -> tuple[dict[str, Any], list[str]]:
        errors: list[str] = []
        title = (request.form.get("title") or "").strip()
        if not title:
            errors.append("El título es obligatorio.")
        try:
            price_usd = parse_price(request.form.get("price_usd") or "")
        except ValueError:
            price_usd = None
            errors.append("El precio en USD no es un número válido.")
        try:
            price_bcv_usd = parse_price(request.form.get("price_bcv_usd") or "")
        except ValueError:
            price_bcv_usd = None
            errors.append("El precio en bolívares no es un número válido.")
        status = request.form.get("status") or "available"
        if status not in db.PRODUCT_STATUSES:
            status = "available"
            errors.append("El estado seleccionado no es válido.")
        form_data = {
            "title": title,
            "price_usd": "" if price_usd is None else _num_text(price_usd),
            "price_bcv_usd": "" if price_bcv_usd is None else _num_text(price_bcv_usd),
            "keywords": (request.form.get("keywords") or "").strip(),
            "preferred_message": (request.form.get("preferred_message") or "").strip(),
            "sold_message": (request.form.get("sold_message") or "").strip(),
            "status": status,
            "auto_initial_enabled": request.form.get("auto_initial_enabled") in {
                "1",
                "on",
                "true",
                "yes",
            },
        }
        return form_data, errors

    def worker_status() -> dict[str, Any]:
        if worker is None:
            return {
                "state": "disabled",
                "message": "Worker desactivado en este arranque (solo interfaz).",
                "last_error": None,
                "last_scan_at": None,
                "last_send_at": None,
                "active": False,
                "scanning": False,
            }
        return worker.get_status()

    # ------------------------------------------------------------------
    # Páginas
    # ------------------------------------------------------------------

    @app.get("/")
    def index():
        return redirect(url_for("inbox"))

    @app.get("/inbox")
    def inbox():
        return render_template("inbox.html", active="inbox")

    @app.get("/products")
    def products_list():
        products = db.list_products(include_media=True)
        return render_template(
            "products.html", active="products", products=decorate_products(products)
        )

    @app.route("/products/new", methods=["GET", "POST"])
    @app.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
    def product_form(product_id: int | None = None):
        if request.method == "POST":
            form_data, errors = parse_product_form()
            existing = db.get_product(product_id, include_media=True) if product_id else None
            if product_id and existing is None:
                abort(404)
            media = existing.get("media", []) if existing else []

            remove_media: list[int] = []
            for raw in request.form.getlist("remove_media"):
                try:
                    remove_media.append(int(raw))
                except (TypeError, ValueError):
                    continue
            if remove_media:
                if db.media_in_flight(remove_media):
                    errors.append(
                        "No puedes quitar un archivo que está en un envío en curso. "
                        "Espera a que termine o deja el archivo."
                    )

            if errors:
                return render_product_form(
                    product_id=product_id,
                    form_data=form_data,
                    media=media,
                    errors=errors,
                )

            try:
                price_usd = parse_price(str(form_data["price_usd"]))
                price_bcv_usd = parse_price(str(form_data["price_bcv_usd"]))
            except ValueError:
                errors.append("Revisa los precios ingresados.")
                return render_product_form(
                    product_id=product_id,
                    form_data=form_data,
                    media=media,
                    errors=errors,
                )

            if product_id:
                okay = db.update_product(
                    product_id,
                    title=form_data["title"],
                    price_usd=price_usd,
                    price_bcv_usd=price_bcv_usd,
                    keywords=form_data["keywords"],
                    preferred_message=form_data["preferred_message"],
                    sold_message=form_data["sold_message"],
                    status=form_data["status"],
                    auto_initial_enabled=form_data["auto_initial_enabled"],
                )
                if not okay:
                    abort(404)
                product_name = form_data["title"]
            else:
                product_id = db.create_product(
                    title=form_data["title"],
                    price_usd=price_usd,
                    price_bcv_usd=price_bcv_usd,
                    keywords=form_data["keywords"],
                    preferred_message=form_data["preferred_message"],
                    sold_message=form_data["sold_message"],
                    status=form_data["status"],
                    auto_initial_enabled=form_data["auto_initial_enabled"],
                )
                product_name = form_data["title"]

            # Quitar multimedia seleccionada (ya validado que no está en vuelo).
            removed_files: list[str] = []
            for mid in remove_media:
                filename = db.delete_media(mid)
                if filename:
                    removed_files.append(filename)
            for filename in removed_files:
                (config.MEDIA_DIR / filename).unlink(missing_ok=True)

            upload_errors: list[str] = []
            for file_storage in request.files.getlist("media"):
                save_upload(product_id, file_storage, upload_errors)

            flash("Producto guardado.", "success")
            for message in upload_errors:
                flash(message, "warning")
            return redirect(url_for("products_list"))

        existing = db.get_product(product_id, include_media=True) if product_id else None
        if product_id and existing is None:
            abort(404)
        if existing:
            form_data = {
                "title": existing.get("title") or "",
                "price_usd": _num_text(existing.get("price_usd")),
                "price_bcv_usd": _num_text(existing.get("price_bcv_usd")),
                "keywords": existing.get("keywords") or "",
                "preferred_message": existing.get("preferred_message") or "",
                "sold_message": existing.get("sold_message") or "",
                "status": existing.get("status") or "available",
                "auto_initial_enabled": bool(existing.get("auto_initial_enabled")),
            }
            media = existing.get("media") or []
        else:
            form_data = {
                "title": "",
                "price_usd": "",
                "price_bcv_usd": "",
                "keywords": "",
                "preferred_message": "",
                "sold_message": "",
                "status": "available",
                "auto_initial_enabled": True,
            }
            media = []
        return render_product_form(
            product_id=product_id, form_data=form_data, media=media
        )

    @app.post("/products/<int:product_id>/delete")
    def product_delete(product_id: int):
        product = db.get_product(product_id)
        if not product:
            abort(404)
        if db.product_in_flight(product_id):
            flash(
                "No se puede eliminar: hay un envío en curso con este producto. "
                "Espera a que termine e intenta de nuevo.",
                "error",
            )
            return redirect(url_for("products_list"))
        filenames = db.delete_product(product_id)
        for filename in filenames:
            (config.MEDIA_DIR / filename).unlink(missing_ok=True)
        flash("Producto eliminado.", "success")
        return redirect(url_for("products_list"))

    @app.get("/reminders")
    def reminders():
        leads = db.list_reminder_leads()
        groups = {
            "awaiting_reply": [],
            "reminder_sent": [],
            "discarded": [],
        }
        for lead in leads:
            groups.setdefault(lead.get("lead_status") or "", []).append(lead)
        reminder_message = (
            db.get_meta("reminder_message", config.DEFAULT_REMINDER_MESSAGE) or ""
        )
        phone_request_reply = (
            db.get_meta("phone_request_reply", config.DEFAULT_PHONE_REQUEST_REPLY) or ""
        )
        return render_template(
            "reminders.html",
            active="reminders",
            groups=groups,
            reminder_message=reminder_message,
            phone_request_reply=phone_request_reply,
            worker=worker_status(),
        )

    @app.post("/reminders/messages")
    def reminders_save_messages():
        reminder_message = (request.form.get("reminder_message") or "").strip()
        phone_request_reply = (
            request.form.get("phone_request_reply") or ""
        ).strip()
        if not reminder_message:
            flash("El mensaje de recordatorio no puede quedar vacío.", "error")
        else:
            db.set_meta("reminder_message", reminder_message)
            db.set_meta("phone_request_reply", phone_request_reply)
            flash("Mensajes guardados.", "success")
        return redirect(url_for("reminders"))

    @app.get("/media/<path:filename>")
    def media_file(filename: str):
        return send_from_directory(config.MEDIA_DIR, filename)

    # ------------------------------------------------------------------
    # API JSON para la bandeja
    # ------------------------------------------------------------------

    @app.get("/api/products")
    def api_products():
        products = decorate_products(db.list_products(include_media=True))
        return jsonify({"products": products})

    @app.get("/api/inbox")
    def api_inbox():
        pending = [_draft_json(d) for d in db.list_pending_drafts()]
        recent = [_draft_json(d) for d in db.recent_drafts(40)]
        return jsonify(
            {
                "pending": pending,
                "recent": recent,
                "status": worker_status(),
            }
        )

    @app.post("/api/drafts/<int:draft_id>/send")
    def api_send(draft_id: int):
        if worker is None:
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "El worker está desactivado: no se pueden enviar mensajes.",
                    }
                ),
                503,
            )
        draft = db.get_draft(draft_id)
        if not draft:
            return jsonify({"ok": False, "error": "El borrador no existe."}), 404
        if draft.get("status") != "pending":
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "Este borrador ya no está pendiente. Recarga la bandeja.",
                    }
                ),
                409,
            )

        payload = request.get_json(silent=True) or {}
        reply_text = str(payload.get("reply_text") or "").strip()
        media_ids = _int_list(payload.get("media_ids"))
        product_id = payload.get("product_id")
        try:
            product_id = int(product_id) if product_id not in (None, "") else None
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Producto no válido."}), 400

        if not reply_text and not media_ids:
            return (
                jsonify(
                    {"ok": False, "error": "Escribe un mensaje o selecciona al menos un archivo."}
                ),
                400,
            )
        if product_id is not None and db.get_product(product_id) is None:
            return jsonify({"ok": False, "error": "El producto seleccionado no existe."}), 400
        if media_ids:
            existing = {int(m["id"]) for m in db.get_media_for_ids(media_ids)}
            missing = [mid for mid in media_ids if mid not in existing]
            if missing:
                return (
                    jsonify(
                        {
                            "ok": False,
                            "error": "Algún archivo seleccionado ya no existe. "
                            "Recarga la bandeja y vuelve a intentarlo.",
                        }
                    ),
                    400,
                )

        if not db.queue_draft(
            draft_id,
            reply_text=reply_text,
            media_ids=media_ids,
            product_id=product_id,
        ):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "El borrador cambió de estado. Recarga la bandeja.",
                    }
                ),
                409,
            )
        worker.activate(scan=False)
        worker.notify()
        return jsonify({"ok": True, "status": worker.get_status()})

    @app.post("/api/drafts/<int:draft_id>/ignore")
    def api_ignore(draft_id: int):
        if not db.ignore_draft(draft_id):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "El borrador ya no está pendiente. Recarga la bandeja.",
                    }
                ),
                409,
            )
        return jsonify({"ok": True})

    @app.post("/api/worker/scan")
    def api_worker_scan():
        if worker is None:
            return jsonify({"ok": False, "error": "Worker desactivado."}), 503
        payload = request.get_json(silent=True) or {}
        enabled = payload.get("enabled")
        if not isinstance(enabled, bool):
            return jsonify({"ok": False, "error": "Falta el campo enabled."}), 400
        worker.set_scan_enabled(enabled)
        return jsonify({"ok": True, "status": worker.get_status()})

    @app.post("/api/worker/pause")
    def api_pause():
        """Alias heredado del botón anterior; ahora pausa/reanuda el escaneo."""
        if worker is None:
            return jsonify({"ok": False, "error": "Worker desactivado."}), 503
        payload = request.get_json(silent=True) or {}
        paused = payload.get("paused")
        if not isinstance(paused, bool):
            paused = bool(worker.get_status().get("scanning"))
        worker.set_scan_enabled(not paused)
        return jsonify({"ok": True, "status": worker.get_status()})

    # ------------------------------------------------------------------
    # Errores
    # ------------------------------------------------------------------

    @app.errorhandler(RequestEntityTooLarge)
    def handle_too_large(error):  # noqa: ARG001
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "La petición es demasiado grande."}), 413
        flash(
            "El archivo o los archivos superan el límite permitido. "
            "Prueba con archivos más pequeños.",
            "error",
        )
        return redirect(request.referrer or url_for("products_list"))

    return app


# ---------------------------------------------------------------------------
# Serialización
# ---------------------------------------------------------------------------

def _num_text(value: Any) -> str:
    if value is None or value == "":
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:.2f}".rstrip("0").rstrip(".")


def _friendly_time(value: Any) -> str:
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return str(value)
    return parsed.strftime("%d/%m/%Y %H:%M")


def _int_list(value: Any) -> list[int]:
    if not isinstance(value, list):
        return []
    result: list[int] = []
    seen: set[int] = set()
    for item in value:
        try:
            number = int(item)
        except (TypeError, ValueError):
            continue
        if number not in seen:
            seen.add(number)
            result.append(number)
    return result


def _draft_json(draft: dict[str, Any]) -> dict[str, Any]:
    result = dict(draft)
    try:
        result["messages"] = json.loads(draft.get("messages_json") or "[]")
    except (TypeError, ValueError):
        result["messages"] = []
    try:
        result["media_ids"] = [int(i) for i in json.loads(draft.get("media_ids_json") or "[]")]
    except (TypeError, ValueError, AttributeError):
        result["media_ids"] = []
    result.pop("messages_json", None)
    result.pop("media_ids_json", None)
    phone = phones.normalize_phone(result.get("phone")) or ""
    result["phone"] = phone
    result["phone_display"] = phones.display_phone(phone)
    result["whatsapp_url"] = phones.whatsapp_url(phone)
    result["status_label"] = {
        "pending": "Pendiente",
        "queued": "En cola",
        "sending": "Enviando",
        "sent": "Enviado",
        "ignored": "Ignorado",
        "superseded": "Reemplazado",
    }.get(result.get("status") or "", result.get("status") or "")
    return result
