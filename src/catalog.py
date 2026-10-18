from dataclasses import dataclass
from pathlib import Path
import yaml

@dataclass(frozen=True)
class Product:
    keywords: tuple[str, ...]
    nombre: str
    precio_usd: int
    mensajes: tuple[str, ...]
    precio_bcv_usd: int | None = None

    def render_replies(self) -> list[str]:
        """Genera la lista de textos finales reemplazando las variables."""
        return [
            msg.format(
                precio_usd=self.precio_usd,
                precio_bcv_usd=self.precio_bcv_usd or ""
            )
            for msg in self.mensajes
        ]

def load_catalog(filepath: str) -> list[Product]:
    path = Path(filepath)
    if not path.exists():
        print(f"Advertencia: No se encontró el archivo {filepath}.")
        return []
    
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [
        Product(
            keywords=tuple(p["keywords"]),
            nombre=p["nombre"],
            precio_usd=p["precio_usd"],
            precio_bcv_usd=p.get("precio_bcv_usd"),
            mensajes=tuple(p["mensajes"])
        ) for p in data.get("products", [])
    ]

def find_product(message_text: str, catalog: list[Product]) -> Product | None:
    text_lower = message_text.lower()
    for product in catalog:
        if any(kw.lower() in text_lower for kw in product.keywords):
            return product
    return None