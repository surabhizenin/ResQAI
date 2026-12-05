"""OpenStreetMap Nominatim proxy (reverse geocoding + landmark search).

Results are always returned as *candidates*. A landmark match is never treated as a
verified caller location; the operator decides.
Respect the Nominatim usage policy: max 1 request/second, identifying User-Agent.
"""
import threading
import time

import requests

from . import config

_last_call = 0.0
_lock = threading.Lock()


class GeocodeError(RuntimeError):
    pass


def _get(path, params):
    global _last_call
    with _lock:
        wait = 1.05 - (time.time() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.time()
    try:
        resp = requests.get(f"{config.NOMINATIM_URL}/{path}", params={**params, "format": "jsonv2"},
                            headers={"User-Agent": config.GEOCODER_USER_AGENT,
                                     "Accept-Language": "en"}, timeout=10)
    except requests.RequestException as exc:
        raise GeocodeError(f"Geocoder unreachable: {exc}") from exc
    if resp.status_code != 200:
        raise GeocodeError(f"Geocoder HTTP {resp.status_code}")
    return resp.json()


def reverse(lat, lon):
    data = _get("reverse", {"lat": lat, "lon": lon, "zoom": 18, "addressdetails": 1})
    if not data or "error" in data:
        return {"address": None, "note": "No address found for these coordinates."}
    return {"address": data.get("display_name"), "components": data.get("address", {}),
            "osm_type": data.get("osm_type"), "note": "Reverse-geocoded from coordinates (OpenStreetMap)."}


def search(query, lat=None, lon=None, limit=6):
    params = {"q": query, "limit": limit, "addressdetails": 0}
    if lat is not None and lon is not None:
        d = 0.25  # ~25 km bias box around the current map centre
        params["viewbox"] = f"{lon - d},{lat + d},{lon + d},{lat - d}"
        params["bounded"] = 0
    data = _get("search", params)
    return [{"name": r.get("name") or r.get("display_name", "").split(",")[0],
             "address": r.get("display_name"), "lat": float(r["lat"]), "lon": float(r["lon"]),
             "category": f"{r.get('category', '')}/{r.get('type', '')}".strip("/")}
            for r in data]
