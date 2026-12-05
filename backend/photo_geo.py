"""Read the GPS geotag (EXIF) from a photo the caller sends.

The photo itself is never stored: only the location metadata is extracted and the image
bytes are discarded. A geotag shows where the photo was TAKEN, which may not be where the
caller is now, so the result is always treated as approximate until the operator confirms.
"""
import base64
import io
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone

from PIL import ExifTags, Image, ImageOps, UnidentifiedImageError

from . import config
from .coords import parse_coordinates

try:  # iPhone HEIC photos, if pillow-heif is installed
    from pillow_heif import register_heif_opener
    register_heif_opener()
    HEIC_SUPPORTED = True
except ImportError:
    HEIC_SUPPORTED = False

GPS_IFD = 0x8825
EXIF_IFD = 0x8769
MAX_PIXELS = 80_000_000  # guard against decompression bombs
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class PhotoGeoError(ValueError):
    pass


def _to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        if isinstance(v, tuple) and len(v) == 2 and v[1]:
            return v[0] / v[1]
        raise


def _dms_to_deg(dms, ref):
    d, m, s = (_to_float(x) for x in dms)
    deg = d + m / 60 + s / 3600
    return -deg if str(ref).upper() in ("S", "W") else deg


def _parse_exif_time(value, offset=None):
    if not value:
        return None
    try:
        dt = datetime.strptime(str(value).strip("\x00 "), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    if offset:  # e.g. "+05:30"
        try:
            sign = 1 if offset[0] == "+" else -1
            hh, mm = offset[1:].split(":")
            from datetime import timedelta
            dt = dt.replace(tzinfo=timezone(sign * timedelta(hours=int(hh), minutes=int(mm))))
        except (ValueError, IndexError):
            pass
    return dt


def _open(raw):
    try:
        img = Image.open(io.BytesIO(raw))
        img.verify()  # cheap integrity check without decoding pixels
        return Image.open(io.BytesIO(raw))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError) as exc:
        hint = "" if HEIC_SUPPORTED else " (iPhone HEIC photos need: pip install pillow-heif)"
        raise PhotoGeoError(f"This file is not a readable image{hint}.") from exc


def _exif_geotag(img, filename):
    """Hidden EXIF GPS tag. Returns metadata dict or None if the photo has no GPS tag."""
    exif = img.getexif()
    gps = exif.get_ifd(GPS_IFD) if exif else {}
    if not gps or 2 not in gps or 4 not in gps:
        return None
    try:
        lat = _dms_to_deg(gps[2], gps.get(1, "N"))
        lon = _dms_to_deg(gps[4], gps.get(3, "E"))
    except (TypeError, ValueError, ZeroDivisionError) as exc:
        raise PhotoGeoError("The photo's location tag is damaged and cannot be read.") from exc
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        raise PhotoGeoError("The photo's location tag is invalid (0,0 or out of range).")

    altitude = None
    if 6 in gps:
        try:
            altitude = round(_to_float(gps[6]) * (-1 if gps.get(5) in (1, b"\x01") else 1), 1)
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    accuracy = None
    if 31 in gps:  # GPSHPositioningError, metres
        try:
            accuracy = round(_to_float(gps[31]), 1)
        except (TypeError, ValueError, ZeroDivisionError):
            pass

    exif_ifd = exif.get_ifd(EXIF_IFD)
    taken = _parse_exif_time(exif_ifd.get(36867) or exif.get(306), exif_ifd.get(36881))
    # GPS time is always UTC and is the most trustworthy clock in the file
    gps_time = None
    if 29 in gps and 7 in gps:
        try:
            h, m, s = (_to_float(x) for x in gps[7])
            d = datetime.strptime(str(gps[29]).strip("\x00 "), "%Y:%m:%d")
            gps_time = d.replace(hour=int(h), minute=int(m), second=int(s), tzinfo=timezone.utc)
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    captured = gps_time or taken
    age_minutes = None
    if captured is not None:
        ref = captured if captured.tzinfo else captured.replace(tzinfo=None)
        now = datetime.now(timezone.utc) if ref.tzinfo else datetime.now()
        age_minutes = int((now - ref).total_seconds() // 60)

    make = str(exif.get(271) or "").strip("\x00 ")
    model = str(exif.get(272) or "").strip("\x00 ")
    return {
        "lat": round(lat, 7),
        "lon": round(lon, 7),
        "altitude_m": altitude,
        "accuracy_m": accuracy,
        "captured_at": captured.isoformat() if captured else None,
        "captured_clock": "GPS (UTC)" if gps_time else ("camera clock" if taken else None),
        "age_minutes": age_minutes,
        "device": " ".join(x for x in (make, model) if x) or None,
        "image_size": f"{img.width}×{img.height}",
        "filename": filename,
        "method": "exif",
        "method_label": "Hidden GPS tag saved by the camera (EXIF)",
    }




# ---------------------------------------------------------------- XMP (some apps use it instead of EXIF)

def _xmp_value(raw_text, name):
    m = re.search(rf'{name}\s*=\s*"([^"]+)"', raw_text) or re.search(rf"<{name}>([^<]+)</{name}>", raw_text)
    return m.group(1).strip() if m else None


def _xmp_coord(v):
    """XMP GPS form 'DDD,MM.mmmK' or 'DDD,MM,SSK', or plain decimal."""
    if v is None:
        return None
    m = re.fullmatch(r"(\d{1,3}),(\d{1,2}(?:\.\d+)?)(?:,(\d{1,2}(?:\.\d+)?))?([NSEW])", v.strip(), re.I)
    if m:
        val = int(m.group(1)) + float(m.group(2)) / 60 + (float(m.group(3)) / 3600 if m.group(3) else 0)
        return -val if m.group(4).upper() in ("S", "W") else val
    try:
        return float(v)
    except ValueError:
        return None


def _xmp_geotag(raw, img, filename):
    start = raw.find(b"<x:xmpmeta")
    if start < 0:
        return None
    text = raw[start:raw.find(b"</x:xmpmeta>", start) + 12].decode("utf-8", "ignore")
    lat = _xmp_coord(_xmp_value(text, "exif:GPSLatitude"))
    lon = _xmp_coord(_xmp_value(text, "exif:GPSLongitude"))
    if lat is None or lon is None:  # drones and some camera apps
        lat = _xmp_coord(_xmp_value(text, r"[\w-]+:(?:Gps)?Latitude"))
        lon = _xmp_coord(_xmp_value(text, r"[\w-]+:(?:Gps)?Longitude"))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    taken = _xmp_value(text, "exif:DateTimeOriginal") or _xmp_value(text, "xmp:CreateDate")
    return _meta(lat, lon, img, filename, "xmp", "Hidden GPS tag in the photo's XMP data", taken_iso=taken)


# ---------------------------------------------------------------- printed stamp (geotag camera apps)

def _tesseract_cmd():
    cmd = os.getenv("TESSERACT_CMD") or shutil.which("tesseract")
    if not cmd:
        for guess in (r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                      r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                      "/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract"):
            if os.path.exists(guess):
                return guess
    return cmd


def ocr_available():
    return bool(_tesseract_cmd())


def _ocr_variants(img):
    """Stamps sit in a band at the bottom (sometimes top) as white text on a dark box."""
    img = ImageOps.exif_transpose(img).convert("L")
    w, h = img.size
    regions = [img.crop((0, int(h * 0.55), w, h)), img, img.crop((0, 0, w, int(h * 0.35)))]
    for region in regions:
        scale = max(1.0, 1800 / max(1, region.width))
        if scale > 1:
            region = region.resize((int(region.width * scale), int(region.height * scale)), Image.LANCZOS)
        region = ImageOps.autocontrast(region)
        yield ImageOps.invert(region)  # white-on-dark stamp → dark-on-white for OCR
        yield region


def _ocr(img):
    cmd = _tesseract_cmd()
    if not cmd:
        return None, None
    texts = []
    for variant in _ocr_variants(img):
        buf = io.BytesIO()
        variant.save(buf, "PNG")
        try:
            out = subprocess.run([cmd, "stdin", "stdout", "--psm", "6"], input=buf.getvalue(),
                                 capture_output=True, timeout=25)
        except (OSError, subprocess.TimeoutExpired):
            return None, "Tesseract could not run"
        text = out.stdout.decode("utf-8", "ignore")
        texts.append(text)
        hit = parse_coordinates(text)
        if hit:
            return hit, text
    return None, "\n".join(texts)


def _gemini_read_stamp(img):
    from .gemini_client import GeminiError, generate_json_with_image
    small = ImageOps.exif_transpose(img).convert("RGB")
    small.thumbnail((1600, 1600))
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=88)
    prompt = (
        "This photo may have a location stamp printed on it by a geotag camera app, usually a "
        "text box at the bottom with an address, latitude/longitude and date/time. Transcribe "
        "EXACTLY the characters printed on the image. Do not estimate a location from what the "
        "scene looks like. If no coordinates are printed, return null for coordinates_text.\n"
        'Return JSON: {"coordinates_text": str|null, "address_text": str|null, "datetime_text": str|null}')
    try:
        raw = generate_json_with_image(prompt, base64.b64encode(buf.getvalue()).decode(), "image/jpeg")
    except GeminiError as exc:
        return None, None, str(exc)
    text = raw.get("coordinates_text") or ""
    hit = parse_coordinates(text) if text else None
    return hit, raw, None


def _stamp_meta(hit, img, filename, method, label, stamp_text, address_text=None, datetime_text=None):
    lat, lon, matched = hit
    meta = _meta(lat, lon, img, filename, method, label)
    meta.update({"stamp_coordinates": matched,
                 "stamp_text": re.sub(r"\s+", " ", (stamp_text or "")).strip()[:400] or None,
                 "stamp_address": address_text, "stamp_datetime": datetime_text})
    return meta


def _meta(lat, lon, img, filename, method, label, taken_iso=None):
    exif = img.getexif()
    make = str(exif.get(271) or "").strip("\x00 ")
    model = str(exif.get(272) or "").strip("\x00 ")
    exif_ifd = exif.get_ifd(EXIF_IFD)
    taken = _parse_exif_time(exif_ifd.get(36867) or exif.get(306), exif_ifd.get(36881))
    if taken is None and taken_iso:
        try:
            taken = datetime.fromisoformat(taken_iso.replace("Z", "+00:00"))
        except ValueError:
            taken = None
    age = None
    if taken is not None:
        now = datetime.now(timezone.utc) if taken.tzinfo else datetime.now()
        age = int((now - taken).total_seconds() // 60)
    return {"lat": round(lat, 7), "lon": round(lon, 7), "altitude_m": None, "accuracy_m": None,
            "captured_at": taken.isoformat() if taken else None,
            "captured_clock": "camera clock" if taken else None, "age_minutes": age,
            "device": " ".join(x for x in (make, model) if x) or None,
            "image_size": f"{img.width}×{img.height}", "filename": filename,
            "method": method, "method_label": label}


# ---------------------------------------------------------------- entry point

def locate_photo(file_storage):
    """Find a location in a photo: hidden EXIF tag, hidden XMP tag, then the printed stamp
    (offline OCR, then Gemini if configured). Raises PhotoGeoError with a diagnosis."""
    raw = file_storage.read()
    if not raw:
        raise PhotoGeoError("The file is empty.")
    img = _open(raw)
    name = file_storage.filename

    meta = _exif_geotag(img, name) or _xmp_geotag(raw, img, name)
    if meta:
        return meta

    tried = []
    hit, text = _ocr(img)
    if hit:
        return _stamp_meta(hit, img, name, "stamp-ocr",
                           "Coordinates printed on the photo, read by OCR. Check them against the photo",
                           text)
    if text is not None:
        tried.append("read the printed text offline (no coordinates found)")
    if config.gemini_enabled():
        hit, raw_g, err = _gemini_read_stamp(img)
        if hit:
            return _stamp_meta(hit, img, name, "stamp-gemini",
                               "Coordinates printed on the photo, read by Gemini. Check them against the photo",
                               raw_g.get("coordinates_text"), raw_g.get("address_text"), raw_g.get("datetime_text"))
        tried.append("asked Gemini to read the printed text" + (f" (failed: {err})" if err else " (no coordinates printed)"))

    exif = img.getexif()
    if not exif:
        why = ("The file has no camera data at all, so it was re-saved or sent through an app "
               "(WhatsApp, Telegram, screenshots, some gallery pickers) that removes it.")
    else:
        why = "The file has camera data but no location, so camera location was off when it was taken."
    how = (" ResQAI also " + " and ".join(tried) + "." if tried else
           " To read coordinates printed on the photo automatically, install Tesseract OCR or add a "
           "Gemini key (see README).")
    raise PhotoGeoError(
        f"No location found in this photo. {why}{how} If coordinates are printed on the photo, "
        "type them in the box below, or use GPS, landmarks or a pin.")


# kept for backwards compatibility
def extract_geotag(file_storage):
    return locate_photo(file_storage)
