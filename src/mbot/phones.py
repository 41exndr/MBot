"""Detección y normalización de teléfonos móviles venezolanos.

Los prefijos móviles vigentes (CONATEL) son 412, 414, 416, 422, 424 y 426.
No se consideran teléfonos fijos (0212, 0234, etc.).
"""

from __future__ import annotations

import re
import unicodedata

MOBILE_PREFIXES = ("412", "414", "416", "422", "424", "426")
MOBILE_PREFIXES_TEXT = ", ".join(MOBILE_PREFIXES)

# Acepta formatos como:
#   04141234567, 0414-1234567, 0414 123 45 67, +58 414 1234567,
#   584141234567, 4141234567, 0058 414 1234567
_SEPARATORS = r"[\s\-\.\(\)/]*"
_PHONE_RE = re.compile(
    rf"(?<!\d)(?:(?:\+|00)?58{_SEPARATORS})?(?:0{_SEPARATORS})?"
    rf"(?:{'|'.join(MOBILE_PREFIXES)})(?:{_SEPARATORS}\d){{7}}(?!\d)"
)

_ACCENT_RE = re.compile(r"[\u0300-\u036f]")

_NEGATIVE_HINTS = (
    "no tengo",
    "no uso",
    "no manejo",
    "sin whatsapp",
    "sin telefono",
    "sin numero",
    "no tengo whatsapp",
    "no tengo telefono",
    "no tengo numero",
)
_PHONE_WORDS = (
    "whatsapp",
    "wassap",
    "wasap",
    "guasap",
    "telefono",
    "celular",
    "numero",
)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not _ACCENT_RE.match(ch))
    return text.casefold()


def normalize_phone(raw: str | None) -> str | None:
    """Devuelve el móvil en formato internacional 58XXXXXXXXXX o None."""
    if not raw:
        return None
    digits = re.sub(r"\D", "", str(raw))
    if digits.startswith("0058"):
        digits = digits[4:]
    elif digits.startswith("58"):
        digits = digits[2:]
    if digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[:3] in MOBILE_PREFIXES and digits.isdigit():
        return "58" + digits
    return None


def extract_phones(text: str | None) -> list[str]:
    """Extrae todos los móviles venezolanos encontrados, sin repetir y en orden."""
    if not text:
        return []
    found: list[str] = []
    for match in _PHONE_RE.finditer(text):
        normalized = normalize_phone(match.group(0))
        if normalized and normalized not in found:
            found.append(normalized)
    return found


def extract_phone(text: str | None) -> str | None:
    """Devuelve el último móvil válido del texto (el más reciente si hay varios)."""
    phones = extract_phones(text)
    return phones[-1] if phones else None


def phone_requested(text: str | None) -> bool:
    """True si el mensaje parece pedir un número, pero no contiene uno."""
    if not text:
        return False
    if extract_phone(text):
        return False
    folded = _fold(text)
    if any(hint in folded for hint in _NEGATIVE_HINTS):
        return False
    return any(word in folded for word in _PHONE_WORDS)


def display_phone(normalized: str | None) -> str:
    if not normalized:
        return ""
    local = normalized[2:] if normalized.startswith("58") else normalized
    if len(local) == 10:
        return f"+58 {local[:3]}-{local[3:]}"
    return "+" + normalized


def whatsapp_url(normalized: str | None) -> str:
    if not normalized:
        return ""
    return f"https://wa.me/{normalized}"
