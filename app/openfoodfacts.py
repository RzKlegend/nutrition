import math
import os
import re
import httpx
from .schemas import ProductInput

OFF_URL = "https://world.openfoodfacts.org/api/v2/product/{}"
FIELDS = "code,product_name,brands,quantity,ingredients_text,allergens,serving_size,nutriments,product_quantity_unit"

class UpstreamError(Exception):
    pass

def convert_product(data: dict):
    p = data.get("product") or {}
    if data.get("status") != 1:
        return None
    name = p.get("product_name")
    if not isinstance(name, str) or not name.strip():
        raise UpstreamError("Product has no usable name")
    nutrients = p.get("nutriments") or {}
    mapping = {"energy_kcal":"energy-kcal_100g", "protein_g":"proteins_100g", "carbohydrate_g":"carbohydrates_100g", "sugar_g":"sugars_100g", "added_sugar_g":"added-sugars_100g", "fat_g":"fat_100g", "saturated_fat_g":"saturated-fat_100g", "fibre_g":"fiber_100g", "sodium_mg":"sodium_100g"}
    values = {}
    for field, key in mapping.items():
        try:
            if nutrients.get(key.removesuffix("_100g") + "_modifier") in ("<", ">", "≤", "≥", "~"):
                values[field] = None
                continue
            value = float(nutrients[key])
            if field == "sodium_mg":
                value *= 1000  # Open Food Facts uses grams for sodium.
            limit = 900 if field == "energy_kcal" else (100000 if field == "sodium_mg" else 100)
            values[field] = value if math.isfinite(value) and 0 <= value <= limit else None
        except (KeyError, ValueError, TypeError):
            values[field] = None
    # Package quantity does not establish the basis of normalized nutrition values.
    basis = "unknown"
    serving = p.get("serving_size") or ""
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(g|ml)\s*", str(serving), re.I)
    serving_size = float(match.group(1)) if match and match.group(2).lower() == basis else None
    return ProductInput(name=name, brand=p.get("brands") or None, quantity=p.get("quantity") or None,
                        ingredients=p.get("ingredients_text") or None, allergens=p.get("allergens") or None,
                        basis=basis, serving_size=serving_size, **values)

async def fetch_product(barcode: str):
    headers = {"User-Agent": os.getenv("OFF_USER_AGENT", "NutritionPrototype/0.1 (contact: set OFF_USER_AGENT)")}
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=headers, follow_redirects=False) as client:
            response = await client.get(OFF_URL.format(barcode), params={"fields": FIELDS})
            response.raise_for_status()
            return convert_product(response.json())
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise UpstreamError("Open Food Facts is unavailable or returned invalid data") from exc


async def search_products(query: str):
    """Return unverified search candidates, never persisted automatically."""
    terms = " ".join(re.findall(r"[^\W_]+", query, flags=re.UNICODE))[:120].strip()
    if not terms:
        return []
    headers = {"User-Agent": os.getenv("OFF_USER_AGENT", "NutritionPrototype/0.1 (contact: set OFF_USER_AGENT)")}
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=headers) as client:
            response = await client.post("https://search.openfoodfacts.org/search", json={"q":terms, "page_size":10, "fields":["code", "product_name", "brands", "quantity"]})
            response.raise_for_status()
            body = response.json()
            hits = body.get("hits")
            if not isinstance(hits, list):
                raise ValueError("Invalid search result")
            products = []
            for hit in hits:
                if not isinstance(hit, dict):
                    continue
                code = str(hit.get("code") or "")
                name = hit.get("product_name")
                if not code.isascii() or not code.isdigit() or not 8 <= len(code) <= 14 or not isinstance(name, str) or not name.strip():
                    continue
                brands = hit.get("brands")
                if isinstance(brands, list):
                    brands = ", ".join(str(x).split(":", 1)[-1] for x in brands)
                products.append({"barcode":code, "name":name, "brand":brands or None, "quantity":hit.get("quantity"), "source":"Open Food Facts"})
            return products
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
        raise UpstreamError("Open Food Facts search is unavailable or returned invalid data") from exc

