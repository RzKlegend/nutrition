"""Shared image validation and barcode decoding."""
from io import BytesIO
import warnings
from PIL import Image, ImageOps, UnidentifiedImageError
import zxingcpp

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 20_000_000

class InvalidImage(Exception):
    pass

def load_image(content: bytes):
    if not content or len(content) > MAX_BYTES:
        raise InvalidImage("Image must be between 1 byte and 8 MiB.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as original:
                if original.format not in {"JPEG", "PNG", "WEBP"}:
                    raise InvalidImage("Use a JPEG, PNG or WebP image.")
                if original.width * original.height > MAX_PIXELS:
                    raise InvalidImage("Image is too large; maximum is 20 megapixels.")
                return ImageOps.exif_transpose(original).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise InvalidImage("Could not read the image.") from exc

def decode_barcodes(content: bytes):
    image = load_image(content)
    matches = zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.EAN13 | zxingcpp.BarcodeFormat.EAN8 | zxingcpp.BarcodeFormat.UPCA)
    return sorted({match.text for match in matches if match.text.isascii() and match.text.isdigit() and len(match.text) in (8, 12, 13)})
