"""Conservative label text parsing; every result requires human review."""
import re

LABELS = [
    (r"(?:added\s+sugars?)", "added_sugar_g", "g"),
    (r"(?:saturated\s+fat(?:ty\s+acids)?|saturated\s+fat)", "saturated_fat_g", "g"),
    (r"(?:total\s+sugars?|sugars?)", "sugar_g", "g"),
    (r"(?:total\s+fat|fat)", "fat_g", "g"),
    (r"(?:dietary\s+fib(?:re|er)|fib(?:re|er))", "fibre_g", "g"),
    (r"(?:total\s+carbohydrates?|carbohydrates?)", "carbohydrate_g", "g"),
    (r"(?:proteins?)", "protein_g", "g"),
    (r"(?:energy|calories?)", "energy_kcal", "kcal"),
    (r"(?:sodium)", "sodium_mg", "mg"),
]
VALUE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(kcal|mg|g)\b", re.I)
BASIS = re.compile(r"\bper\s*100\s*(g|ml)\b", re.I)

def parse_label(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    draft, evidence, conflicts = {}, {}, set()
    headers = {m.group(1).lower() for line in lines for m in BASIS.finditer(line)}
    # Multiple bases or serving columns are ambiguous without a real table parser.
    ambiguous = len(headers) != 1 or bool(re.search(r"\bper\s*(?:serv(?:e|ing)|portion)\b", text, re.I))
    if not ambiguous:
        draft["basis"] = next(iter(headers))
        evidence["basis"] = next(line for line in lines if BASIS.search(line))
    for line in lines:
        ingredients = re.match(r"^ingredients?\s*[:\-]\s*(.+)$", line, re.I)
        if ingredients:
            value = ingredients.group(1).strip()
            if "ingredients" in draft and draft["ingredients"] != value:
                conflicts.add("ingredients")
            else:
                draft["ingredients"] = value
                evidence["ingredients"] = line
        if ambiguous or BASIS.search(line) or re.search(r"[%<>≤≥~]", line):
            continue
        values = list(VALUE.finditer(line))
        if len(values) != 1:
            continue
        value = float(values[0].group(1))
        for pattern, field, unit in LABELS:
            if re.match(r"^\s*" + pattern + r"\s*[:\-]?\s*", line, re.I):
                matched_prefix = re.match(r"^\s*" + pattern + r"\s*[:\-]?\s*", line, re.I)
                if values[0].start() != matched_prefix.end() or values[0].group(2).lower() != unit:
                    break
                # Reject anything after the value, e.g. a second unlabelled numeric column.
                if line[values[0].end():].strip():
                    break
                limit = 900 if field == "energy_kcal" else (100000 if field == "sodium_mg" else 100)
                if value > limit:
                    break
                if field in draft and draft[field] != value:
                    conflicts.add(field)
                else:
                    draft[field], evidence[field] = value, line
                break
    for field in conflicts:
        draft.pop(field, None)
        evidence.pop(field, None)
    return {"draft":draft, "evidence":evidence, "conflicts":sorted(conflicts),
            "nutrition_basis_ambiguous":ambiguous,
            "notice":"Suggestions only. Check every field, unit and allergen against the original package; nothing is saved automatically."}
