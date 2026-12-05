"""Runtime configuration. All secrets come from environment variables (.env)."""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # python-dotenv is optional at runtime
    pass

BASE_DIR = Path(__file__).resolve().parent.parent


def _bool(name, default=False):
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
GEMINI_TIMEOUT = int(os.getenv("GEMINI_TIMEOUT", "40"))

# Force the rule-based demo engine even when a key is present.
FORCE_DEMO_MODE = _bool("RESQAI_DEMO_MODE", False)

WHISPER_MODEL_SIZE = os.getenv("WHISPER_MODEL_SIZE", "small")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")

DATABASE_PATH = os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "resqai.db"))

NOMINATIM_URL = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org")
GEOCODER_USER_AGENT = os.getenv("GEOCODER_USER_AGENT", "ResQAI-Prototype/1.0 (local demo)")

MAX_AUDIO_MB = int(os.getenv("MAX_AUDIO_MB", "25"))
SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "dev-only-change-me")


def gemini_enabled():
    return bool(GEMINI_API_KEY) and not FORCE_DEMO_MODE
