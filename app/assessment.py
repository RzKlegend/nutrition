"""Deterministic nutrition summaries; values are not medical advice."""
from .main_types import NUTRIENTS

# FSSAI labelling reference values for an average adult, not individual targets.
REFERENCES = {"energy_kcal": 2000, "added_sugar_g": 50, "saturated_fat_g": 22, "sodium_mg": 2000}
REFERENCE_SOURCE = "https://stg-old.fssai.gov.in/upload/uploadfiles/files/Comp_Labelling%20Display_Version%20VIII_09_09_2025.pdf"

def calculate_portion(item, amount):
    return {name: None if getattr(item, name) is None else round(getattr(item, name) * amount / 100, 2) for name in NUTRIENTS}

def assessment(item, amount):
    nutrients = calculate_portion(item, amount)
    percentages = {key: None if getattr(item, key) is None else round(getattr(item, key) * amount / 100 / reference * 100, 1)
                   for key, reference in REFERENCES.items()}
    energy = item.energy_kcal
    protein = item.protein_g
    protein_per_100_kcal = round(protein / energy * 100, 1) if protein is not None and energy is not None and energy > 0 else None
    missing = [name for name, value in nutrients.items() if value is None]
    return {
        "barcode": item.barcode,
        "product_name": item.name,
        "portion": {"amount": amount, "unit": item.basis},
        "nutrients": nutrients,
        "protein_g_per_100_kcal": protein_per_100_kcal,
        "adult_reference_percent": percentages,
        "missing_nutrients": missing,
        "ingredients": item.ingredients,
        "allergens": item.allergens,
        "source": item.source,
        "source_url": item.source_url,
        "reference_source": REFERENCE_SOURCE,
        "notes": ["Reference percentages are based on average adult labelling values, not personal targets.",
                  "Values depend on the product data and selected portion; verify the current label.",
                  "A product's suitability depends on your overall diet, goals and health needs."]
    }

