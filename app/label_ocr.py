"""Local OCR for label photographs. Output must be checked by a person."""
from functools import lru_cache
from threading import Lock
import numpy as np
from rapidocr_onnxruntime import RapidOCR
from .scanning import load_image

_engine_lock = Lock()

@lru_cache(maxsize=1)
def get_engine():
    return RapidOCR()

def read_label(content: bytes):
    image = load_image(content)
    with _engine_lock:
        result, _ = get_engine()(np.asarray(image))
    lines = []
    for box, text, confidence in result or []:
        lines.append({"text": text, "confidence": round(float(confidence), 3)})
    return {"text": "\n".join(line["text"] for line in lines), "lines": lines,
            "notice": "OCR can misread ingredients, allergens, units and numbers. Compare with the label before saving or making decisions."}
