"""Parse latitude/longitude out of free text, e.g. the stamp a geotag camera app prints
on a photo ("Lat 12.971599° Long 77.594566°"), OCR output, or what the operator types.

Accepted forms (case-insensitive, OCR noise tolerated):
    Lat 12.971599° Long 77.594566°
    Latitude: 12.9716  Longitude: 77.5946
    12.9716, 77.5946
    12.9716 N 77.5946 E
    12°58'17.8"N 77°35'40.4"E
    N 12° 58.297' E 77° 35.673'
"""
import re

_DEG = r"[°º˚o*]?"
_NUM = r"[-+]?\d{1,3}(?:[.,]\d+)?"


def _clean(text):
    t = text or ""
    # common OCR confusions inside numbers
    t = t.replace("’", "'").replace("‘", "'").replace("′", "'").replace("″", '"').replace("“", '"').replace("”", '"')
    t = re.sub(r"(?<=\d)[oO](?=\d)", "0", t)
    t = re.sub(r"(?<=\d)[lI|](?=\d)", "1", t)
    # decimal comma ("12,971599") only when that number has no decimal point already,
    # so "12.9716,77.5946" stays a pair
    t = re.sub(r"(?<![\d.])(\d{1,3}),(\d{3,})", r"\1.\2", t)
    return t


def _valid(lat, lon):
    return -90 <= lat <= 90 and -180 <= lon <= 180 and not (abs(lat) < 1e-6 and abs(lon) < 1e-6)


def _dms(d, m=None, s=None, hemi=None):
    val = abs(float(d)) + (float(m) / 60 if m else 0) + (float(s) / 3600 if s else 0)
    neg = str(d).startswith("-") or (hemi or "").upper() in ("S", "W")
    return -val if neg else val


def parse_coordinates(text):
    """Return (lat, lon, matched_text) or None. Never guesses: requires two numbers that
    form a valid coordinate pair in a recognisable pattern."""
    t = _clean(text)

    # 1. Degrees-minutes-seconds with hemispheres: 12°58'17.8"N 77°35'40.4"E  /  N 12° 58.297' E 77° 35.673'
    dms = (r"(?:([NS])\s*)?(\d{1,3})\s*[°º˚o*]\s*(\d{1,2}(?:\.\d+)?)\s*['`]\s*(?:(\d{1,2}(?:\.\d+)?)\s*\"?)?\s*([NS])?")
    dms_e = dms.replace("[NS]", "[EW]")
    m = re.search(dms + r"[\s,;/]*" + dms_e, t, re.I)
    if m:
        h1 = m.group(1) or m.group(5)
        h2 = m.group(6) or m.group(10)
        if h1 and h2:
            lat = _dms(m.group(2), m.group(3), m.group(4), h1)
            lon = _dms(m.group(7), m.group(8), m.group(9), h2)
            if _valid(lat, lon):
                return round(lat, 7), round(lon, 7), m.group(0).strip()

    # 2. Labelled decimal: "Lat 12.97° Long 77.59°", "Latitude: 12.97, Longitude: 77.59"
    m = re.search(rf"\blat(?:itude)?\b\s*[:=]?\s*({_NUM})\s*{_DEG}\s*([NS])?"
                  rf"[\s\S]{{0,40}}?\blon(?:g(?:itude)?)?\b\s*[:=]?\s*({_NUM})\s*{_DEG}\s*([EW])?", t, re.I)
    if m:
        lat = _dms(m.group(1), hemi=m.group(2))
        lon = _dms(m.group(3), hemi=m.group(4))
        if _valid(lat, lon):
            return round(lat, 7), round(lon, 7), m.group(0).strip()

    # 3. Decimal with hemisphere letters: "12.9716 N, 77.5946 E" or "N 12.9716 E 77.5946"
    m = re.search(rf"([NS])?\s*({_NUM})\s*{_DEG}\s*([NS])?[\s,;/]+([EW])?\s*({_NUM})\s*{_DEG}\s*([EW])?", t, re.I)
    if m and (m.group(1) or m.group(3)) and (m.group(4) or m.group(6)) and "." in m.group(2) + m.group(5):
        lat = _dms(m.group(2), hemi=m.group(1) or m.group(3))
        lon = _dms(m.group(5), hemi=m.group(4) or m.group(6))
        if _valid(lat, lon):
            return round(lat, 7), round(lon, 7), m.group(0).strip()

    # 4. Bare decimal pair "12.9716, 77.5946" (needs ≥3 decimals each, to avoid random numbers)
    m = re.search(r"([-+]?\d{1,3}\.\d{3,})\s*[°º]?\s*[,;/ ]\s*([-+]?\d{1,3}\.\d{3,})", t)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if _valid(lat, lon):
            return round(lat, 7), round(lon, 7), m.group(0).strip()
    return None
