"""Coincidencia de productos y renderizado de mensajes."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

from . import config

_PLACEHOLDER_RE = re.compile(r"\{(titulo|precio_usd|precio_bcv_usd|nombre)\}")
_NUMBERS_RE = re.compile(r"\d+")
_VARIANT_DENOM_RE = re.compile(r"(\d+)\s*(?:en|in)\s*1\b", re.IGNORECASE)

DEFAULT_AVAILABLE = (
    "¡Hola {nombre}! Sí, {titulo} está disponible."
    "{precio_extra}"
)

DEFAULT_SOLD = "Hola {nombre}, gracias por tu mensaje. Ese producto ya está vendido."


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFD", (text or "").lower())
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", text).strip()


def format_number(value: Any) -> str:
    if value is None or value == "":
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value).strip()
    if number.is_integer():
        return str(int(number))
    return f"{number:.2f}".rstrip("0").rstrip(".")


def split_keywords(keywords: str | Iterable[str]) -> list[str]:
    if isinstance(keywords, str):
        parts = re.split(r"[,;\n]+", keywords)
    else:
        parts = list(keywords)
    result: list[str] = []
    seen: set[str] = set()
    for part in parts:
        cleaned = str(part).strip()
        key = normalize(cleaned)
        if cleaned and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def render_message(template: str, product: dict[str, Any] | None, contact_name: str) -> str:
    product = product or {}
    mapping = {
        "titulo": str(product.get("title") or ""),
        "precio_usd": format_number(product.get("price_usd")),
        "precio_bcv_usd": format_number(product.get("price_bcv_usd")),
        "nombre": (contact_name or "").strip(),
    }
    return _PLACEHOLDER_RE.sub(lambda m: mapping.get(m.group(1), m.group(0)), template or "")


def numeric_tokens(text: str) -> set[str]:
    """Números usados para distinguir variantes (por ejemplo, 4 en 1 y 5 en 1)."""
    # En "4 en 1" y "5 en 1" el 1 final es el denominador común, no la variante.
    # Sin esto, ambos productos compartirían el 1 y parecerían compatibles.
    cleaned = _VARIANT_DENOM_RE.sub(r"\1", text or "")
    tokens = set()
    for raw in _NUMBERS_RE.findall(cleaned):
        try:
            tokens.add(str(int(raw)))
        except ValueError:
            tokens.add(raw)
    return tokens


def _available_fallback(product: dict[str, Any]) -> str:
    extra = ""
    usd = format_number(product.get("price_usd"))
    bcv = format_number(product.get("price_bcv_usd"))
    if usd and bcv:
        extra = f" Precio: ${usd} // ${bcv} en bolívares."
    elif usd:
        extra = f" Precio: ${usd}."
    elif bcv:
        extra = f" Precio: ${bcv} en bolívares."
    return DEFAULT_AVAILABLE.replace("{precio_extra}", extra)


def suggested_reply(
    product: dict[str, Any] | None, contact_name: str
) -> tuple[str, list[int]]:
    """Devuelve (mensaje sugerido, ids de multimedia) para un producto."""
    if not product:
        return "", []
    product_with_media = product
    media = product_with_media.get("media") or []
    media_ids = [int(m["id"]) for m in media]

    if product.get("status") == "sold":
        template = (product.get("sold_message") or "").strip() or DEFAULT_SOLD
        return render_message(template, product, contact_name).strip(), []

    template = (product.get("preferred_message") or "").strip()
    if not template:
        template = _available_fallback(product)
    return render_message(template, product, contact_name).strip(), media_ids


def auto_initial_message(product: dict[str, Any] | None, contact_name: str) -> tuple[str, list[int]]:
    """Mensaje inicial configurado por el vendedor y multimedia del producto."""
    if not product:
        return "", []
    media_ids = [int(m["id"]) for m in product.get("media") or []]
    template = (product.get("preferred_message") or "").strip()
    if not template:
        return "", media_ids
    return render_message(template, product, contact_name).strip(), media_ids


def sold_suggestion(product: dict[str, Any] | None, contact_name: str) -> str:
    if not product or product.get("status") != "sold":
        return ""
    template = (product.get("sold_message") or "").strip() or DEFAULT_SOLD
    return render_message(template, product, contact_name).strip()


def match_product(
    listing_title: str,
    messages: Iterable[dict[str, Any]],
    products: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Elige el producto cuyo título/palabras clave mejor coinciden con la publicación."""
    listing = normalize(listing_title or "")
    listing_numbers = numeric_tokens(listing_title or "")
    message_text = normalize(
        " ".join(str(m.get("text") or "") for m in messages if not m.get("outgoing"))
    )
    candidates: list[tuple[float, dict[str, Any]]] = []

    for product in products:
        title = normalize(product.get("title") or "")
        keywords = split_keywords(product.get("keywords") or "")
        product_numbers = numeric_tokens(
            " ".join([str(product.get("title") or ""), " ".join(keywords)])
        )
        # Un producto de 5 funciones no debe responder a una publicación de
        # 4 funciones. Si ambos lados traen números y no comparten ninguno,
        # la coincidencia se descarta y el chat pasa a revisión manual.
        if listing_numbers and product_numbers and listing_numbers.isdisjoint(product_numbers):
            continue
        score = 0.0
        if title and title in listing:
            score += 12.0
        if listing_numbers and product_numbers and listing_numbers.intersection(product_numbers):
            score += 6.0
        for keyword in keywords:
            kw = normalize(keyword)
            if not kw:
                continue
            if kw in listing:
                score += 3.0 + min(len(kw), 30)
            elif kw in message_text:
                score += 0.8 + min(len(kw), 30) * 0.25
        if score > 0:
            candidates.append((score, product))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    if len(candidates) > 1 and abs(candidates[0][0] - candidates[1][0]) < 0.01:
        return None
    return candidates[0][1]


def is_system_chat(name: str) -> bool:
    return normalize(name) in {normalize(n) for n in config.SYSTEM_CHAT_NAMES}
