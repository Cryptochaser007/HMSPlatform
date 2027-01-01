"""Hospital print identity. Only accept raster banners and discard source metadata."""
import base64
from io import BytesIO

from fastapi import HTTPException
from PIL import Image, ImageOps
from reportlab.platypus import Image as PDFImage
from reportlab.platypus import Spacer
from sqlalchemy import text

MAX_BYTES = 2 * 1024 * 1024


def normalize(raw: bytes) -> bytes:
    try:
        with Image.open(BytesIO(raw), formats=["PNG", "JPEG"]) as source:
            if source.width * source.height > 8_000_000 or getattr(source, "is_animated", False):
                raise HTTPException(422, "Choose a still image up to 8 megapixels.")
            image = ImageOps.exif_transpose(source)
            if not 3 <= image.width / image.height <= 12:
                raise HTTPException(422, "Crop just the wide header. Use an aspect ratio between 3:1 and 12:1.")
            image.thumbnail((1800, 500), Image.Resampling.LANCZOS)
            rgba = image.convert("RGBA")
            clean = Image.new("RGB", image.size, "white")
            clean.paste(rgba, mask=rgba.getchannel("A"))
            output = BytesIO()
            clean.save(output, "PNG")
            return output.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "Choose a valid PNG or JPEG banner.") from exc


async def header_for(db, hospital_id):
    return await db.scalar(text("""
        SELECT document_header FROM public.hospitals
        WHERE id=:hid AND id=public.hms_current_hospital_id() AND NOT is_deleted
    """), {"hid": hospital_id})


def preview(raw):
    return {"image": "data:image/png;base64," + base64.b64encode(raw).decode("ascii") if raw else None}


def banner(raw, document, max_height=None):
    if not raw:
        return []
    image = PDFImage(BytesIO(raw))
    scale = min((document.width - 12) / image.imageWidth, (max_height or document.pagesize[1] * 0.13) / image.imageHeight)
    image.drawWidth, image.drawHeight = image.imageWidth * scale, image.imageHeight * scale
    return [image, Spacer(1, 6)]


def demographics(dob, gender, on):
    parts = []
    if dob and on >= dob:
        years = on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))
        parts.append(f"Age {years} yr" if years else f"Age {(on - dob).days} days")
    if gender:
        parts.append(str(getattr(gender, "value", gender)).title())
    return "  |  ".join(parts)
