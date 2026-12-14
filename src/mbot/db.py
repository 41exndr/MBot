"""Persistencia local en SQLite para MBot."""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator, Sequence

from . import config

log = logging.getLogger(__name__)

PRODUCT_STATUSES = ("available", "reserved", "sold")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    price_usd REAL,
    price_bcv_usd REAL,
    keywords TEXT NOT NULL DEFAULT '',
    preferred_message TEXT NOT NULL DEFAULT '',
    sold_message TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'available',
    auto_initial_enabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS product_media (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL,
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('image', 'video')),
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_key TEXT NOT NULL UNIQUE,
    href TEXT NOT NULL,
    contact_name TEXT NOT NULL DEFAULT '',
    listing_title TEXT NOT NULL DEFAULT '',
    product_id INTEGER,
    last_incoming_text TEXT NOT NULL DEFAULT '',
    last_incoming_fingerprint TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT,
    initial_sent_at TEXT,
    last_outgoing_at TEXT,
    last_outgoing_text TEXT,
    last_incoming_at TEXT,
    phone TEXT,
    lead_status TEXT NOT NULL DEFAULT 'unknown',
    reminder_due_at TEXT,
    reminder_sent_at TEXT,
    discard_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL,
    href TEXT NOT NULL,
    buyer_name TEXT NOT NULL DEFAULT '',
    listing_title TEXT NOT NULL DEFAULT '',
    product_id INTEGER,
    last_incoming_text TEXT NOT NULL DEFAULT '',
    last_incoming_fingerprint TEXT NOT NULL DEFAULT '',
    phone TEXT,
    messages_json TEXT NOT NULL DEFAULT '[]',
    reply_text TEXT NOT NULL DEFAULT '',
    media_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    sent_at TEXT,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_drafts_status ON drafts(status);
CREATE INDEX IF NOT EXISTS idx_drafts_conversation ON drafts(conversation_id);
CREATE INDEX IF NOT EXISTS idx_media_product ON product_media(product_id);
"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def get_meta(key: str, default: str | None = None) -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_meta(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(config.DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 8000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Crea las tablas, importa el catálogo legado y recupera envíos interrumpidos."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.MEDIA_DIR.mkdir(parents=True, exist_ok=True)

    with get_conn() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _migrate_schema(conn)
        _seed_default_meta(conn)

        seeded = conn.execute(
            "SELECT value FROM meta WHERE key = 'catalog_seeded'"
        ).fetchone()
        if seeded is None and config.LEGACY_CATALOG.exists():
            try:
                count = _import_legacy_catalog(conn)
                conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES ('catalog_seeded', '1')"
                )
                if count:
                    log.info("Importados %s productos desde %s", count, config.LEGACY_CATALOG)
            except Exception:
                log.exception("No se pudo importar el catálogo legado")

        # Un borrador que quedó en "sending" pudo haberse enviado o no. Es más seguro
        # devolverlo a pendiente para que el usuario lo revise antes de reintentar.
        conn.execute(
            """
            UPDATE drafts
               SET status = 'pending',
                   error = 'El envío anterior se interrumpió. Revisa en Messenger antes de reintentar.',
                   updated_at = ?
             WHERE status = 'sending'
            """,
            (now_iso(),),
        )
        _backfill_lead_data(conn)


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Agrega columnas nuevas a bases de datos creadas por versiones anteriores."""

    def columns(table: str) -> set[str]:
        return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}

    product_columns = columns("products")
    if "auto_initial_enabled" not in product_columns:
        conn.execute(
            "ALTER TABLE products ADD COLUMN auto_initial_enabled INTEGER NOT NULL DEFAULT 0"
        )

    conversation_columns = columns("conversations")
    for name, ddl in (
        ("initial_sent_at", "TEXT"),
        ("last_outgoing_at", "TEXT"),
        ("last_outgoing_text", "TEXT"),
        ("last_incoming_at", "TEXT"),
        ("phone", "TEXT"),
        ("lead_status", "TEXT NOT NULL DEFAULT 'unknown'"),
        ("reminder_due_at", "TEXT"),
        ("reminder_sent_at", "TEXT"),
        ("discard_at", "TEXT"),
    ):
        if name not in conversation_columns:
            conn.execute(f"ALTER TABLE conversations ADD COLUMN {name} {ddl}")

    draft_columns = columns("drafts")
    if "phone" not in draft_columns:
        conn.execute("ALTER TABLE drafts ADD COLUMN phone TEXT")

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_conversations_lead ON conversations(lead_status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_conversations_reminder ON conversations(reminder_due_at)"
    )


def _seed_default_meta(conn: sqlite3.Connection) -> None:
    defaults = {
        "reminder_message": config.DEFAULT_REMINDER_MESSAGE,
        "phone_request_reply": config.DEFAULT_PHONE_REQUEST_REPLY,
    }
    for key, value in defaults.items():
        conn.execute(
            "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)", (key, value)
        )


def _backfill_lead_data(conn: sqlite3.Connection) -> None:
    """Completa datos derivados (teléfono y estado) en bases de datos anteriores."""
    from . import phones

    conn.execute(
        """
        UPDATE conversations
           SET lead_status = 'manual'
         WHERE lead_status = 'unknown'
           AND id IN (
               SELECT conversation_id FROM drafts
                WHERE status IN ('pending', 'queued', 'sending')
           )
        """
    )

    # Teléfonos guardados en el último mensaje entrante de cada borrador.
    draft_rows = conn.execute(
        "SELECT id, conversation_id, last_incoming_text, messages_json, phone FROM drafts"
    ).fetchall()
    for row in draft_rows:
        if row["phone"]:
            continue
        phone = phones.extract_phone(row["last_incoming_text"])
        if not phone:
            try:
                messages = json.loads(row["messages_json"] or "[]")
            except (TypeError, ValueError):
                messages = []
            for message in reversed(messages if isinstance(messages, list) else []):
                if message.get("outgoing"):
                    continue
                phone = phones.extract_phone(message.get("text"))
                if phone:
                    break
        if phone:
            conn.execute(
                "UPDATE drafts SET phone = ? WHERE id = ? AND phone IS NULL",
                (phone, row["id"]),
            )

    # Teléfonos guardados en la conversación (o recuperados de sus borradores).
    conversation_rows = conn.execute(
        "SELECT id, last_incoming_text, phone FROM conversations"
    ).fetchall()
    for row in conversation_rows:
        if row["phone"]:
            continue
        phone = phones.extract_phone(row["last_incoming_text"])
        if not phone:
            draft_phone = conn.execute(
                """
                SELECT phone FROM drafts
                 WHERE conversation_id = ? AND phone IS NOT NULL AND phone != ''
                 ORDER BY id DESC LIMIT 1
                """,
                (row["id"],),
            ).fetchone()
            phone = draft_phone["phone"] if draft_phone else None
        if phone:
            conn.execute(
                "UPDATE conversations SET phone = ? WHERE id = ? AND phone IS NULL",
                (phone, row["id"]),
            )


def _import_legacy_catalog(conn: sqlite3.Connection) -> int:
    import yaml  # import perezoso: solo se necesita para la migración

    data = yaml.safe_load(config.LEGACY_CATALOG.read_text(encoding="utf-8")) or {}
    products = data.get("products") or []
    now = now_iso()
    count = 0
    for item in products:
        title = str(item.get("nombre") or item.get("title") or "Producto").strip()
        keywords_raw = item.get("keywords") or []
        if isinstance(keywords_raw, (list, tuple)):
            keywords = ", ".join(str(k).strip() for k in keywords_raw if str(k).strip())
        else:
            keywords = str(keywords_raw)
        mensajes = item.get("mensajes") or []
        preferred = item.get("mensaje") or "\n\n".join(str(m) for m in mensajes)
        conn.execute(
            """
            INSERT INTO products
                (title, price_usd, price_bcv_usd, keywords, preferred_message,
                 sold_message, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, '', 'available', ?, ?)
            """,
            (
                title,
                _number_or_none(item.get("precio_usd")),
                _number_or_none(item.get("precio_bcv_usd")),
                keywords,
                str(preferred),
                now,
                now,
            ),
        )
        count += 1
    return count


def _number_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Productos y multimedia
# ---------------------------------------------------------------------------

def _validate_status(status: str) -> str:
    return status if status in PRODUCT_STATUSES else "available"


def list_products(*, include_media: bool = False) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM products ORDER BY id DESC")]
        media_by_product: dict[int, list[dict[str, Any]]] = {}
        if include_media:
            for media in conn.execute(
                "SELECT * FROM product_media ORDER BY product_id, sort_order, id"
            ):
                media_by_product.setdefault(media["product_id"], []).append(dict(media))
        for row in rows:
            if include_media:
                row["media"] = media_by_product.get(row["id"], [])
        return rows


def get_product(product_id: int, *, include_media: bool = False) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if not row:
            return None
        product = dict(row)
        if include_media:
            product["media"] = [
                dict(m)
                for m in conn.execute(
                    "SELECT * FROM product_media WHERE product_id = ? ORDER BY sort_order, id",
                    (product_id,),
                )
            ]
        return product


def create_product(
    *,
    title: str,
    price_usd: float | None,
    price_bcv_usd: float | None,
    keywords: str,
    preferred_message: str,
    sold_message: str,
    status: str,
    auto_initial_enabled: bool = True,
) -> int:
    now = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO products
                (title, price_usd, price_bcv_usd, keywords, preferred_message,
                 sold_message, status, auto_initial_enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                title,
                price_usd,
                price_bcv_usd,
                keywords,
                preferred_message,
                sold_message,
                _validate_status(status),
                1 if auto_initial_enabled else 0,
                now,
                now,
            ),
        )
        return int(cur.lastrowid)


def update_product(
    product_id: int,
    *,
    title: str,
    price_usd: float | None,
    price_bcv_usd: float | None,
    keywords: str,
    preferred_message: str,
    sold_message: str,
    status: str,
    auto_initial_enabled: bool = True,
) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE products
               SET title = ?, price_usd = ?, price_bcv_usd = ?, keywords = ?,
                   preferred_message = ?, sold_message = ?, status = ?,
                   auto_initial_enabled = ?, updated_at = ?
             WHERE id = ?
            """,
            (
                title,
                price_usd,
                price_bcv_usd,
                keywords,
                preferred_message,
                sold_message,
                _validate_status(status),
                1 if auto_initial_enabled else 0,
                now_iso(),
                product_id,
            ),
        )
        return cur.rowcount > 0


def list_media(product_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM product_media WHERE product_id = ? ORDER BY sort_order, id",
                (product_id,),
            )
        ]


def get_media(media_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM product_media WHERE id = ?", (media_id,)
        ).fetchone()
        return dict(row) if row else None


def add_product_media(
    product_id: int, filename: str, original_name: str, kind: str
) -> int:
    now = now_iso()
    with get_conn() as conn:
        next_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM product_media WHERE product_id = ?",
            (product_id,),
        ).fetchone()[0]
        cur = conn.execute(
            """
            INSERT INTO product_media
                (product_id, filename, original_name, kind, sort_order, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (product_id, filename, original_name, kind, next_order, now),
        )
        return int(cur.lastrowid)


def media_in_flight(media_ids: Sequence[int]) -> bool:
    ids = [int(i) for i in media_ids]
    if not ids:
        return False
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT media_ids_json FROM drafts WHERE status IN ('queued', 'sending')"
        ).fetchall()
    for row in rows:
        try:
            current = set(json.loads(row["media_ids_json"] or "[]"))
        except (TypeError, ValueError):
            continue
        if current.intersection(ids):
            return True
    return False


def product_in_flight(product_id: int) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS n FROM drafts
             WHERE product_id = ? AND status IN ('queued', 'sending')
            """,
            (product_id,),
        ).fetchone()
    return bool(row and row["n"])


def delete_media(media_id: int) -> str | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM product_media WHERE id = ?", (media_id,)
        ).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM product_media WHERE id = ?", (media_id,))
        _remove_media_from_drafts(conn, {int(media_id)})
        return row["filename"]


def delete_product(product_id: int) -> list[str]:
    with get_conn() as conn:
        media = conn.execute(
            "SELECT id, filename FROM product_media WHERE product_id = ?", (product_id,)
        ).fetchall()
        media_ids = {int(m["id"]) for m in media}
        conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
        if media_ids:
            _remove_media_from_drafts(conn, media_ids)
        return [m["filename"] for m in media]


def _remove_media_from_drafts(conn: sqlite3.Connection, media_ids: set[int]) -> None:
    rows = conn.execute(
        "SELECT id, media_ids_json FROM drafts WHERE media_ids_json IS NOT NULL"
    ).fetchall()
    for row in rows:
        try:
            current = json.loads(row["media_ids_json"] or "[]")
        except (TypeError, ValueError):
            continue
        if not isinstance(current, list):
            continue
        cleaned = [mid for mid in current if int(mid) not in media_ids]
        if cleaned != current:
            conn.execute(
                "UPDATE drafts SET media_ids_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(cleaned), now_iso(), row["id"]),
            )


# ---------------------------------------------------------------------------
# Conversaciones y borradores
# ---------------------------------------------------------------------------

def get_or_create_conversation(
    *,
    thread_key: str,
    href: str,
    contact_name: str,
    listing_title: str,
    product_id: int | None,
) -> dict[str, Any]:
    now = now_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE thread_key = ?", (thread_key,)
        ).fetchone()
        if row:
            conn.execute(
                """
                UPDATE conversations
                   SET href = ?, contact_name = ?, listing_title = ?,
                       product_id = COALESCE(?, product_id), updated_at = ?
                 WHERE id = ?
                """,
                (href, contact_name, listing_title, product_id, now, row["id"]),
            )
            conv_id = row["id"]
        else:
            cur = conn.execute(
                """
                INSERT INTO conversations
                    (thread_key, href, contact_name, listing_title, product_id,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (thread_key, href, contact_name, listing_title, product_id, now, now),
            )
            conv_id = int(cur.lastrowid)
        result = conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (conv_id,)
        ).fetchone()
        return dict(result)


def get_conversation(conversation_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        return dict(row) if row else None


def create_draft_for_incoming(
    *,
    conversation_id: int,
    href: str,
    buyer_name: str,
    listing_title: str,
    product_id: int | None,
    last_incoming_text: str,
    fingerprint: str,
    messages: list[dict[str, Any]],
    reply_text: str,
    media_ids: Sequence[int],
    phone: str | None = None,
    error: str | None = None,
) -> int:
    """Crea el borrador y actualiza la conversación en una sola transacción."""
    now = now_iso()
    messages_json = json.dumps(messages, ensure_ascii=False)
    media_json = json.dumps([int(i) for i in media_ids])
    with get_conn() as conn:
        # Si el comprador escribió de nuevo, los borradores anteriores del mismo
        # chat quedan obsoletos. Nunca tocamos uno que ya esté queued/sending.
        conn.execute(
            """
            UPDATE drafts
               SET status = 'superseded',
                   error = 'Se recibió un mensaje nuevo; este borrador quedó obsoleto.',
                   updated_at = ?
             WHERE conversation_id = ? AND status = 'pending'
            """,
            (now, conversation_id),
        )
        cur = conn.execute(
            """
            INSERT INTO drafts
                (conversation_id, href, buyer_name, listing_title, product_id,
                 last_incoming_text, last_incoming_fingerprint, phone, messages_json,
                 reply_text, media_ids_json, status, error, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
            """,
            (
                conversation_id,
                href,
                buyer_name,
                listing_title,
                product_id,
                last_incoming_text,
                fingerprint,
                phone,
                messages_json,
                reply_text,
                media_json,
                error,
                now,
                now,
            ),
        )
        draft_id = int(cur.lastrowid)
        conn.execute(
            """
            UPDATE conversations
               SET last_incoming_text = ?, last_incoming_fingerprint = ?,
                   product_id = COALESCE(?, product_id), last_seen_at = ?,
                   last_incoming_at = ?, phone = COALESCE(?, phone),
                   lead_status = 'manual', reminder_due_at = NULL,
                   reminder_sent_at = NULL, discard_at = NULL, updated_at = ?
             WHERE id = ?
            """,
            (
                last_incoming_text,
                fingerprint,
                product_id,
                now,
                now,
                phone,
                now,
                conversation_id,
            ),
        )
        return draft_id


def mark_conversation_seen(conversation_id: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE conversations SET last_seen_at = ?, updated_at = ? WHERE id = ?",
            (now_iso(), now_iso(), conversation_id),
        )


def record_auto_initial_sent(
    *,
    conversation_id: int,
    fingerprint: str,
    last_incoming_text: str,
    product_id: int | None,
    last_outgoing_text: str,
    reminder_due_at: str | None,
    sent_at: str | None = None,
) -> None:
    """Registra un mensaje inicial automático y reemplaza borradores viejos."""
    now = sent_at or now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE drafts
               SET status = 'superseded',
                   error = 'Reemplazado por el mensaje inicial automático.',
                   updated_at = ?
             WHERE conversation_id = ? AND status = 'pending'
            """,
            (now, conversation_id),
        )
        conn.execute(
            """
            UPDATE conversations
               SET last_incoming_text = ?, last_incoming_fingerprint = ?,
                   last_seen_at = ?, last_incoming_at = ?,
                   product_id = COALESCE(?, product_id),
                   initial_sent_at = COALESCE(initial_sent_at, ?),
                   last_outgoing_at = ?, last_outgoing_text = ?,
                   lead_status = 'awaiting_reply',
                   reminder_due_at = ?, reminder_sent_at = NULL,
                   discard_at = NULL, updated_at = ?
             WHERE id = ?
            """,
            (
                last_incoming_text,
                fingerprint,
                now,
                now,
                product_id,
                now,
                now,
                last_outgoing_text,
                reminder_due_at,
                now,
                conversation_id,
            ),
        )


def due_reminder_conversations(
    *, now: str | None = None, limit: int = 1
) -> list[dict[str, Any]]:
    current = now or now_iso()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.*, p.title AS product_title
              FROM conversations c
              LEFT JOIN products p ON p.id = c.product_id
             WHERE c.lead_status = 'awaiting_reply'
               AND c.reminder_due_at IS NOT NULL
               AND c.reminder_due_at <= ?
               AND c.reminder_sent_at IS NULL
               AND (c.phone IS NULL OR c.phone = '')
               AND NOT EXISTS (
                   SELECT 1 FROM drafts d
                    WHERE d.conversation_id = c.id
                      AND d.status IN ('pending', 'queued', 'sending')
               )
             ORDER BY c.reminder_due_at ASC, c.id ASC
             LIMIT ?
            """,
            (current, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def mark_reminder_sent(
    conversation_id: int,
    *,
    text: str,
    sent_at: str | None = None,
    discard_at: str,
) -> None:
    now = sent_at or now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE conversations
               SET lead_status = 'reminder_sent',
                   last_outgoing_at = ?, last_outgoing_text = ?,
                   reminder_sent_at = ?, reminder_due_at = NULL,
                   discard_at = ?, updated_at = ?
             WHERE id = ?
            """,
            (now, text, now, discard_at, now, conversation_id),
        )


def reschedule_reminder(conversation_id: int, *, due_at: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE conversations
               SET reminder_due_at = ?, updated_at = ?
             WHERE id = ? AND lead_status = 'awaiting_reply'
            """,
            (due_at, now_iso(), conversation_id),
        )


def discard_overdue_reminders(*, now: str | None = None) -> int:
    current = now or now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE conversations
               SET lead_status = 'discarded', updated_at = ?
             WHERE lead_status = 'reminder_sent'
               AND discard_at IS NOT NULL
               AND discard_at <= ?
               AND (phone IS NULL OR phone = '')
               AND NOT EXISTS (
                   SELECT 1 FROM drafts d
                    WHERE d.conversation_id = conversations.id
                      AND d.status IN ('pending', 'queued', 'sending')
               )
            """,
            (current, current),
        )
        return int(cur.rowcount or 0)


def list_reminder_leads(*, discarded_limit: int = 60) -> list[dict[str, Any]]:
    with get_conn() as conn:
        awaiting = conn.execute(
            """
            SELECT c.*, p.title AS product_title
              FROM conversations c
              LEFT JOIN products p ON p.id = c.product_id
             WHERE c.lead_status = 'awaiting_reply'
               AND (c.phone IS NULL OR c.phone = '')
               AND c.reminder_due_at IS NOT NULL
               AND NOT EXISTS (
                   SELECT 1 FROM drafts d
                    WHERE d.conversation_id = c.id
                      AND d.status IN ('pending', 'queued', 'sending')
               )
             ORDER BY c.reminder_due_at ASC, c.id ASC
            """
        ).fetchall()
        reminded = conn.execute(
            """
            SELECT c.*, p.title AS product_title
              FROM conversations c
              LEFT JOIN products p ON p.id = c.product_id
             WHERE c.lead_status = 'reminder_sent'
               AND (c.phone IS NULL OR c.phone = '')
               AND NOT EXISTS (
                   SELECT 1 FROM drafts d
                    WHERE d.conversation_id = c.id
                      AND d.status IN ('pending', 'queued', 'sending')
               )
             ORDER BY c.reminder_sent_at DESC, c.id DESC
            """
        ).fetchall()
        discarded = conn.execute(
            """
            SELECT c.*, p.title AS product_title
              FROM conversations c
              LEFT JOIN products p ON p.id = c.product_id
             WHERE c.lead_status = 'discarded'
             ORDER BY c.updated_at DESC, c.id DESC
             LIMIT ?
            """,
            (max(0, int(discarded_limit)),),
        ).fetchall()
    return [dict(row) for row in awaiting + reminded + discarded]


def get_draft(draft_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        return dict(row) if row else None


def list_pending_drafts() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM drafts
             WHERE status IN ('pending', 'queued', 'sending')
             ORDER BY created_at ASC, id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def has_pending_drafts() -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM drafts WHERE status = 'pending' LIMIT 1"
        ).fetchone()
    return bool(row)


def recent_drafts(limit: int = 40) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM drafts
             WHERE status NOT IN ('pending', 'queued', 'sending')
             ORDER BY updated_at DESC, id DESC
             LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def queue_draft(
    draft_id: int,
    *,
    reply_text: str,
    media_ids: Sequence[int],
    product_id: int | None,
) -> bool:
    now = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE drafts
               SET reply_text = ?, media_ids_json = ?, product_id = ?,
                   status = 'queued', error = NULL, updated_at = ?
             WHERE id = ? AND status = 'pending'
            """,
            (
                reply_text,
                json.dumps([int(i) for i in media_ids]),
                product_id,
                now,
                draft_id,
            ),
        )
        return cur.rowcount > 0


def ignore_draft(draft_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE drafts
               SET status = 'ignored', error = NULL, updated_at = ?
             WHERE id = ? AND status = 'pending'
            """,
            (now_iso(), draft_id),
        )
        return cur.rowcount > 0


def claim_next_queued_draft() -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT * FROM drafts
             WHERE status = 'queued'
             ORDER BY updated_at ASC, id ASC
             LIMIT 1
            """
        ).fetchone()
        if not row:
            return None
        cur = conn.execute(
            "UPDATE drafts SET status = 'sending', updated_at = ? WHERE id = ? AND status = 'queued'",
            (now_iso(), row["id"]),
        )
        if cur.rowcount <= 0:
            return None
        return dict(row)


def mark_draft_sent(
    draft_id: int,
    warning: str | None = None,
    *,
    outbound_text: str | None = None,
    outbound_at: str | None = None,
    reminder_due_at: str | None = None,
) -> None:
    """Marca el borrador como enviado y, si se indica, actualiza el lead."""
    now = outbound_at or now_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT conversation_id, product_id, phone FROM drafts WHERE id = ?",
            (draft_id,),
        ).fetchone()
        conn.execute(
            """
            UPDATE drafts
               SET status = 'sent', sent_at = ?, error = ?, updated_at = ?
             WHERE id = ?
            """,
            (now, warning, now, draft_id),
        )
        if row and outbound_at:
            conn.execute(
                """
                UPDATE conversations
                   SET last_outgoing_at = ?, last_outgoing_text = ?,
                       product_id = COALESCE(?, product_id),
                       phone = COALESCE(phone, ?),
                       lead_status = 'awaiting_reply',
                       reminder_due_at = ?, reminder_sent_at = NULL,
                       discard_at = NULL, updated_at = ?
                 WHERE id = ?
                """,
                (
                    now,
                    outbound_text or "",
                    row["product_id"],
                    row["phone"],
                    reminder_due_at,
                    now,
                    row["conversation_id"],
                ),
            )


def mark_draft_pending_error(draft_id: int, error: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE drafts
               SET status = 'pending', error = ?, updated_at = ?
             WHERE id = ?
            """,
            (error, now_iso(), draft_id),
        )


def get_media_for_ids(media_ids: Sequence[int]) -> list[dict[str, Any]]:
    ids = [int(i) for i in media_ids]
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM product_media WHERE id IN ({placeholders}) ORDER BY id",
            ids,
        ).fetchall()
    return [dict(r) for r in rows]


def update_product_media_removals(media_ids: Sequence[int]) -> None:
    ids = {int(i) for i in media_ids}
    if not ids:
        return
    with get_conn() as conn:
        _remove_media_from_drafts(conn, ids)
