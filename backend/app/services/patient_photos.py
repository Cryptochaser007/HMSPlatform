"""Validate and normalize photographs before storing private patient objects."""

from io import BytesIO

from fastapi import HTTPException
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_PHOTO_BYTES = 2 * 1024 * 1024
MAX_INPUT_PIXELS = 16_000_000
PHOTO_EXPIRY = 120


def clean_photo(data: bytes) -> bytes:
    if not data or len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, "Choose a JPG or PNG no larger than 2 MB")
    if not data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
        raise HTTPException(415, "The file is not a JPG or PNG image")
    try:
        with Image.open(BytesIO(data)) as candidate:
            if candidate.format not in {"JPEG", "PNG"} or getattr(candidate, "is_animated", False):
                raise HTTPException(415, "Choose a still JPG or PNG image")
            if candidate.width * candidate.height > MAX_INPUT_PIXELS:
                raise HTTPException(413, "The image dimensions are too large")
            candidate.verify()
        with Image.open(BytesIO(data)) as image:
            normalized = (ImageOps.exif_transpose(image) or image).convert("RGB")
            normalized.thumbnail((1200, 1200))
            output = BytesIO()
            normalized.save(output, format="JPEG", quality=86)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(415, "The image is corrupt or unsupported") from None
