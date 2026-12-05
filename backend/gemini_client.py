"""Minimal Gemini client over the public REST API (no SDK version lock-in)."""
import json
import re

import requests

from . import config

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiError(RuntimeError):
    pass


def _strip_fences(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def generate_json_with_image(prompt, image_b64, mime="image/jpeg", temperature=0.0):
    """Vision call: one image + instruction, JSON reply."""
    return _post({
        "contents": [{"role": "user", "parts": [
            {"inlineData": {"mimeType": mime, "data": image_b64}}, {"text": prompt}]}],
        "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
    })


def generate_json(system_prompt, user_content, temperature=0.1):
    """Call Gemini with a system instruction and return parsed JSON. Raises GeminiError."""
    return _post({
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_content}]}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
        },
    })


def _post(body):
    if not config.gemini_enabled():
        raise GeminiError("Gemini is not configured (no GEMINI_API_KEY or demo mode forced).")
    url = ENDPOINT.format(model=config.GEMINI_MODEL)
    try:
        resp = requests.post(
            url,
            headers={"Content-Type": "application/json", "x-goog-api-key": config.GEMINI_API_KEY},
            json=body,
            timeout=config.GEMINI_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise GeminiError(f"Network error calling Gemini: {exc}") from exc
    if resp.status_code != 200:
        try:
            msg = resp.json().get("error", {}).get("message", resp.text[:300])
        except ValueError:
            msg = resp.text[:300]
        raise GeminiError(f"Gemini HTTP {resp.status_code}: {msg}")
    data = resp.json()
    try:
        cand = data["candidates"][0]
        text = "".join(p.get("text", "") for p in cand["content"]["parts"])
    except (KeyError, IndexError) as exc:
        reason = (data.get("promptFeedback") or {}).get("blockReason") or "empty response"
        raise GeminiError(f"Gemini returned no content ({reason}).") from exc
    try:
        return json.loads(_strip_fences(text))
    except json.JSONDecodeError as exc:
        raise GeminiError(f"Gemini returned invalid JSON: {text[:200]}") from exc
