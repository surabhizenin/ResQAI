"""Speech-to-text via faster-whisper (preferred) or openai-whisper.

The model loads lazily on first use and is cached. If neither package is installed the
endpoint reports that clearly so the UI can steer the operator to text input.
"""
import os
import tempfile
import threading

from . import config

_model = None
_engine = None
_lock = threading.Lock()

SUPPORTED = {"en", "kn", "hi", "ta", "te"}


def available_engine():
    try:
        import faster_whisper  # noqa: F401
        return "faster-whisper"
    except ImportError:
        pass
    try:
        import whisper  # noqa: F401
        return "openai-whisper"
    except ImportError:
        return None


def _load():
    global _model, _engine
    with _lock:
        if _model is not None:
            return _model, _engine
        eng = available_engine()
        if eng == "faster-whisper":
            from faster_whisper import WhisperModel
            _model = WhisperModel(config.WHISPER_MODEL_SIZE, device=config.WHISPER_DEVICE,
                                  compute_type=config.WHISPER_COMPUTE_TYPE)
        elif eng == "openai-whisper":
            import whisper
            _model = whisper.load_model(config.WHISPER_MODEL_SIZE)
        else:
            raise RuntimeError("No speech-to-text engine installed. Install faster-whisper "
                               "(pip install faster-whisper) or use text input.")
        _engine = eng
        return _model, _engine


def transcribe(file_storage, language=None):
    """Transcribe an uploaded audio file (werkzeug FileStorage)."""
    lang = language if language in SUPPORTED else None
    model, eng = _load()
    suffix = os.path.splitext(file_storage.filename or "")[1] or ".webm"
    fd, path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    try:
        file_storage.save(path)
        if eng == "faster-whisper":
            segments, info = model.transcribe(path, language=lang, task="transcribe",
                                              vad_filter=True, beam_size=5)
            segs = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()}
                    for s in segments]
            text = " ".join(s["text"] for s in segs).strip()
            detected, prob = info.language, round(float(info.language_probability), 2)
        else:
            res = model.transcribe(path, language=lang, task="transcribe")
            segs = [{"start": round(s["start"], 2), "end": round(s["end"], 2), "text": s["text"].strip()}
                    for s in res.get("segments", [])]
            text = res.get("text", "").strip()
            detected, prob = res.get("language"), None
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    return {
        "text": text, "segments": segs, "detected_language": detected,
        "language_probability": prob, "engine": eng, "model": config.WHISPER_MODEL_SIZE,
        "note": ("Code-mixed speech may be transcribed partly in one script. Review the transcript "
                 "before analysis."),
    }
