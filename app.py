"""ResQAI Flask application: operator-assistance prototype (simulated calls only)."""
import logging

from flask import Flask, jsonify, render_template, request

from backend import config, coords, db, geocode, photo_geo, pipeline, scenarios, transcription

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("resqai")

app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["MAX_CONTENT_LENGTH"] = config.MAX_AUDIO_MB * 1024 * 1024
app.json.sort_keys = False
db.init_db()


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


@app.errorhandler(ApiError)
def _api_error(e):
    return jsonify({"error": e.message}), e.status


@app.errorhandler(ValueError)
def _value_error(e):
    return jsonify({"error": str(e)}), 400


@app.errorhandler(413)
def _too_large(_e):
    return jsonify({"error": f"Audio file is larger than {config.MAX_AUDIO_MB} MB."}), 413


@app.errorhandler(Exception)
def _unhandled(e):
    if hasattr(e, "code") and isinstance(getattr(e, "code"), int) and e.code < 500:
        return jsonify({"error": getattr(e, "description", str(e))}), e.code
    log.exception("Unhandled error")
    return jsonify({"error": "Internal error. Check the server log for details."}), 500


def _load(incident_id):
    inc = db.get_incident(incident_id)
    if not inc:
        raise ApiError(f"Incident {incident_id} not found.", 404)
    return inc["state"]


def _view(state):
    """What the UI needs: full state plus convenience fields."""
    return {
        **state,
        "contradiction_alerts": [c for c in state["contradictions"] if c["status"] == "Unresolved"],
        "requires_operator_verification": True,
        "summary_json": summary_json(state),
    }


def summary_json(state):
    """Compact incident JSON in the shape specified in the project brief."""
    r = state["report"]
    langs = list(dict.fromkeys(l for t in state["turns"] if t["speaker"] == "caller"
                            for l in t.get("understanding", {}).get("detected_languages", [])))
    q = state.get("next_question")
    return {
        "incident_type": r["incident_type"]["value"],
        "language": langs,
        "location": {
            "description": r["location"]["description"], "exact_address": r["location"]["exact_address"],
            "latitude": r["location"]["latitude"], "longitude": r["location"]["longitude"],
            "source": r["location"]["source"], "status": r["location"]["status"],
            "confidence": r["location"]["confidence"],
        },
        "vehicles": r["vehicles"]["value"],
        "victim_count": {"value": r["victim_count"]["value"], "status": r["victim_count"]["status"]},
        "reported_injuries": [{"description": i["description"], "evidence": i["evidence"]}
                              for i in r["reported_injuries"]],
        "immediate_hazards": [h["description"] for h in r["immediate_hazards"]["value"]],
        "missing_information": [m["field"] for m in state["missing"]],
        "contradictions": [{k: c[k] for k in ("field", "previous_value", "new_value", "type", "status")}
                           for c in state["contradictions"]],
        "priority_indicators": [i["label"] for i in state["priority"]["indicators"]],
        "next_question": (q["text_local"] or q["text_english"]) if q else None,
        "operator_verification_required": True,
    }


def _save(state, actor, action, detail=None):
    db.save_state(state["id"], state)
    db.audit(state["id"], actor, action, detail)


# ------------------------------------------------------------------ pages

@app.get("/")
def index():
    return render_template("index.html")


# ------------------------------------------------------------------ system

@app.get("/api/status")
def status():
    return jsonify({
        "mode": "gemini" if config.gemini_enabled() else "demo",
        "gemini_configured": bool(config.GEMINI_API_KEY),
        "demo_forced": config.FORCE_DEMO_MODE,
        "gemini_model": config.GEMINI_MODEL if config.gemini_enabled() else None,
        "speech_engine": transcription.available_engine(),
        "photo_ocr": photo_geo.ocr_available(),
        "whisper_model": config.WHISPER_MODEL_SIZE,
        "database": db.health(),
    })


@app.get("/api/scenarios")
def list_scenarios():
    return jsonify(scenarios.SCENARIOS)


# ------------------------------------------------------------------ incidents

@app.get("/api/incidents")
def list_incidents():
    return jsonify(db.list_incidents())


@app.post("/api/incidents")
def create_incident():
    body = request.get_json(silent=True) or {}
    iid = db.next_incident_id()
    state = pipeline.new_state(iid, body.get("language_hint"))
    db.create_incident(iid, state)
    db.audit(iid, "operator", "incident_created")
    return jsonify(_view(state)), 201


@app.get("/api/incidents/<iid>")
def get_incident(iid):
    return jsonify(_view(_load(iid)))


@app.get("/api/incidents/<iid>/audit")
def get_audit(iid):
    _load(iid)
    return jsonify(db.get_audit(iid))


@app.post("/api/incidents/<iid>/statements")
def add_statement(iid):
    state = _load(iid)
    body = request.get_json(silent=True) or {}
    text = (body.get("text") or "").strip()
    if not text:
        raise ApiError("Enter the caller's statement first.")
    if len(text) > 4000:
        raise ApiError("Statement is too long (4000 characters max).")
    state = pipeline.process_statement(state, text, source=body.get("source", "text"),
                                       language_hint=body.get("language_hint"),
                                       original_text=body.get("original_text"))
    db.add_turn(iid, "caller", body.get("source", "text"), text,
                state["turns"][-1]["understanding"].get("label"))
    _save(state, "system", "statement_processed", {"turn": len(state["turns"]) - 1})
    return jsonify(_view(state))


@app.post("/api/incidents/<iid>/question")
def question_action(iid):
    state = _load(iid)
    body = request.get_json(silent=True) or {}
    state = pipeline.mark_question(state, body.get("action"), body.get("key"))
    if body.get("action") == "asked":
        db.add_turn(iid, "operator", "suggested question", state["turns"][-1]["text"], None)
    _save(state, "operator", f"question_{body.get('action')}", {"key": body.get("key")})
    return jsonify(_view(state))


@app.post("/api/incidents/<iid>/fields/<field>")
def field_action(iid, field):
    state = _load(iid)
    body = request.get_json(silent=True) or {}
    state = pipeline.operator_field(state, field, body.get("action"), body.get("value"))
    _save(state, "operator", f"field_{body.get('action')}", {"field": field, "value": body.get("value")})
    return jsonify(_view(state))


@app.post("/api/incidents/<iid>/contradictions/<int:cid>/resolve")
def resolve(iid, cid):
    state = _load(iid)
    body = request.get_json(silent=True) or {}
    state = pipeline.resolve_contradiction(state, cid, body.get("choice"), body.get("value"))
    _save(state, "operator", "contradiction_resolved", {"id": cid, "choice": body.get("choice")})
    return jsonify(_view(state))


@app.post("/api/incidents/<iid>/location")
def location(iid):
    state = _load(iid)
    body = request.get_json(silent=True) or {}
    state = pipeline.set_location(state, body)
    _save(state, "operator", "location_" + body.get("action", "set"), {"source": body.get("source")})
    return jsonify(_view(state))


@app.post("/api/incidents/<iid>/photo-location")
def photo_location(iid):
    """Read the GPS geotag of a caller's photo. The image is not stored."""
    state = _load(iid)
    f = request.files.get("photo")
    if not f or not f.filename:
        raise ApiError("Choose a photo first.")
    try:
        meta = photo_geo.locate_photo(f)
    except photo_geo.PhotoGeoError as exc:
        db.audit(iid, "operator", "photo_no_geotag", {"filename": f.filename})
        raise ApiError(str(exc), 422)
    try:
        address = geocode.reverse(meta["lat"], meta["lon"]).get("address")
    except geocode.GeocodeError:
        address = None
    state = pipeline.set_location(state, {
        "source": "Photo geotag", "lat": meta["lat"], "lon": meta["lon"],
        "accuracy_m": meta["accuracy_m"], "address": address, "photo": meta,
    })
    _save(state, "operator", "location_photo_geotag",
          {k: meta.get(k) for k in ("lat", "lon", "captured_at", "device", "method")})
    return jsonify({"incident": _view(state), "photo": meta, "address": address})


@app.post("/api/incidents/<iid>/coordinates")
def typed_coordinates(iid):
    """Operator types coordinates, e.g. copied from a geotag stamp printed on a photo."""
    state = _load(iid)
    text = ((request.get_json(silent=True) or {}).get("text") or "").strip()
    if not text:
        raise ApiError("Type the coordinates first, e.g. 12.971599, 77.594566.")
    hit = coords.parse_coordinates(text)
    if not hit:
        raise ApiError("Could not read coordinates. Use a form like 12.971599, 77.594566 or "
                       "Lat 12.971599° Long 77.594566° or 12°58'17.8\"N 77°35'40.4\"E.")
    lat, lon, matched = hit
    try:
        address = geocode.reverse(lat, lon).get("address")
    except geocode.GeocodeError:
        address = None
    state = pipeline.set_location(state, {"source": "Typed coordinates", "lat": lat, "lon": lon,
                                          "address": address})
    _save(state, "operator", "location_typed_coordinates", {"text": text})
    return jsonify({"incident": _view(state), "lat": lat, "lon": lon, "address": address})


@app.post("/api/incidents/<iid>/report")
def final_report(iid):
    state = _load(iid)
    report = pipeline.build_final_report(state)
    db.save_final_report(iid, report)
    _save(state, "operator", "final_report_generated")
    return jsonify(report)


@app.post("/api/incidents/<iid>/close")
def close_incident(iid):
    state = _load(iid)
    state["status"] = "Closed"
    _save(state, "operator", "incident_closed")
    return jsonify(_view(state))


@app.post("/api/scenarios/<sid>/run")
def run_scenario(sid):
    sc = scenarios.get(sid)
    if not sc:
        raise ApiError("Scenario not found.", 404)
    iid = db.next_incident_id()
    state = pipeline.new_state(iid, sc.get("language_hint"), scenario_id=sid)
    db.create_incident(iid, state, scenario_id=sid)
    db.audit(iid, "system", "scenario_started", {"scenario": sid})
    steps = []
    for step in sc["steps"]:
        if step.get("ask"):
            if state.get("next_question"):
                q = state["next_question"]
                state = pipeline.mark_question(state, "asked", q["key"])
                steps.append({"type": "question", "key": q["key"], "text": q["text_english"],
                              "text_local": q["text_local"]})
            continue
        state = pipeline.process_statement(state, step["text"], source="scenario")
        db.add_turn(iid, "caller", "scenario", step["text"], state["turns"][-1]["understanding"].get("label"))
        steps.append({"type": "statement", "input": step["text"], "extracted": summary_json(state),
                      "missing": [m["field"] for m in state["missing"]],
                      "suggested_question": (state["next_question"] or {}).get("text_english")})
    _save(state, "system", "scenario_completed", {"scenario": sid})
    return jsonify({"incident": _view(state), "steps": steps, "scenario": sc})


# ------------------------------------------------------------------ speech + geo

@app.post("/api/transcribe")
def transcribe():
    if "audio" not in request.files:
        raise ApiError("No audio received. Record or upload an audio file.")
    if not transcription.available_engine():
        raise ApiError("Speech recognition is not installed on this server. Install faster-whisper "
                       "(see README) or type the caller's words.", 503)
    try:
        result = transcription.transcribe(request.files["audio"], request.form.get("language"))
    except RuntimeError as exc:
        raise ApiError(str(exc), 503)
    except Exception as exc:  # decoding errors from ffmpeg/av
        log.exception("Transcription failed")
        raise ApiError(f"Could not transcribe this audio: {exc}", 422)
    if not result["text"]:
        raise ApiError("No speech detected in the audio.", 422)
    return jsonify(result)


@app.get("/api/geocode/reverse")
def reverse_geocode():
    try:
        lat, lon = float(request.args["lat"]), float(request.args["lon"])
    except (KeyError, ValueError):
        raise ApiError("lat and lon are required.")
    try:
        return jsonify(geocode.reverse(lat, lon))
    except geocode.GeocodeError as exc:
        return jsonify({"address": None, "note": f"{exc}. Coordinates are still usable."}), 200


@app.get("/api/geocode/search")
def search_geocode():
    q = (request.args.get("q") or "").strip()
    if len(q) < 3:
        raise ApiError("Enter at least 3 characters to search.")
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    try:
        return jsonify({"results": geocode.search(q, lat, lon),
                        "note": "Possible matches only. Not verified caller locations."})
    except geocode.GeocodeError as exc:
        raise ApiError(f"{exc}. Place a pin manually instead.", 502)


if __name__ == "__main__":
    mode = "Gemini (" + config.GEMINI_MODEL + ")" if config.gemini_enabled() else "DEMO (rule-based)"
    log.info("ResQAI starting. Analysis engine: %s. Speech engine: %s", mode,
             transcription.available_engine() or "not installed")
    app.run(host="127.0.0.1", port=int(__import__("os").getenv("PORT", "5000")), debug=False)
