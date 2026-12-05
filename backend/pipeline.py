"""Orchestrates the six-stage pipeline for each caller statement.

Every stage runs on Gemini when configured and falls back to the deterministic rule
engine when Gemini is unavailable or returns something unusable. The pipeline log records
which engine produced each stage so the operator can always see where output came from.

Safety guards applied regardless of engine:
  * evidence verification: AI evidence must appear in the caller's own words, otherwise
    the value is flagged and downgraded to Low confidence;
  * contradictions are never silently overwritten (deterministic diff + Gemini stage 5);
  * missing-information items for fields already filled are dropped;
  * questions already asked or skipped are never re-suggested;
  * operator edits always take precedence over AI extraction.
"""
import copy
import json
import re
import time
from datetime import datetime, timezone

from . import config, rules
from .gemini_client import GeminiError, generate_json
from .lexicon import LANGUAGE_NAMES, QUESTION_BANK, QUESTION_KEYS
from .prompts import (
    PROMPT_1_UNDERSTANDING, PROMPT_2_EXTRACTION, PROMPT_3_MISSING, PROMPT_4_QUESTION,
    PROMPT_5_CONTRADICTION, PROMPT_6_REPORT,
)

CONFIDENCE = {"High", "Medium", "Low", "Unknown"}
INJURY_KINDS = {"not_breathing", "unresponsive", "heavy_bleeding", "bleeding", "struck", "lying",
                "fracture", "burns", "responsive", "general", "operator"}
FIELD_TO_QUESTION = {
    "incident_type": ["emergency_type"], "victim_count": ["victim_count", "other_victims"],
    "location_description": ["location_landmark", "landmark_name"], "vehicles": ["vehicles"],
    "reported_injuries": ["consciousness"], "immediate_hazards": ["hazards"],
}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_state(incident_id, language_hint=None, scenario_id=None):
    return {
        "id": incident_id,
        "status": "Open",
        "created_at": _now(),
        "scenario_id": scenario_id,
        "language_hint": language_hint or None,
        "primary_language": language_hint if language_hint in LANGUAGE_NAMES else "en",
        "mode": "gemini" if config.gemini_enabled() else "demo",
        "turns": [],
        "report": rules.empty_report(),
        "contradictions": [],
        "field_history": {},
        "missing": [],
        "next_question": None,
        "asked_keys": [],
        "skipped_keys": [],
        "priority": {"level": "Unassessed", "indicators": [], "note": ""},
        "location_fix": None,
        "location_history": [],
        "operator_edits": {},
        "operator_alerts": [],
        "pipeline_log": [],
        "final_report": None,
    }


# ------------------------------------------------------------------ utilities

def _norm(s):
    s = (s or "").lower()
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def evidence_supported(evidence, caller_text):
    """True if the evidence quote is grounded in what the caller actually said."""
    ev, src = _norm(evidence), _norm(caller_text)
    if not ev:
        return False
    if ev in src:
        return True
    ev_toks = set(ev.split())
    if not ev_toks:
        return False
    overlap = len(ev_toks & set(src.split())) / len(ev_toks)
    return overlap >= 0.6


def _caller_text(state):
    return " \n".join(t["text"] for t in state["turns"] if t["speaker"] == "caller")


def _conversation_for_prompt(state):
    lines = []
    for t in state["turns"]:
        who = "CALLER" if t["speaker"] == "caller" else "OPERATOR"
        lines.append(f"[{t['index']}] {who}: {t['text']}")
    return "\n".join(lines)


def _log(state, turn, stage, engine, ok=True, error=None, started=None):
    state["pipeline_log"].append({
        "turn": turn, "stage": stage, "engine": engine, "ok": ok, "error": error,
        "ms": int((time.time() - started) * 1000) if started else None,
    })


def _run_stage(state, turn, stage, gemini_fn, fallback_fn):
    """Run a stage on Gemini if enabled, otherwise / on failure use the rule engine."""
    started = time.time()
    if config.gemini_enabled():
        try:
            result = gemini_fn()
            _log(state, turn, stage, f"gemini:{config.GEMINI_MODEL}", True, None, started)
            return result, "gemini"
        except (GeminiError, ValueError, KeyError, TypeError) as exc:
            err = str(exc)[:240]
            started2 = time.time()
            result = fallback_fn()
            _log(state, turn, stage, "demo-rules (fallback)", True, err, started2)
            return result, "fallback"
    result = fallback_fn()
    _log(state, turn, stage, "demo-rules", True, None, started)
    return result, "demo"


def _conf(v):
    return v if v in CONFIDENCE else "Low"


# ------------------------------------------------------------------ Gemini normalisers

def _normalize_understanding(raw, text):
    if not isinstance(raw, dict) or "english_interpretation" not in raw:
        raise ValueError("understanding: missing english_interpretation")
    langs = [l for l in raw.get("detected_languages", []) if l in LANGUAGE_NAMES.values()] or ["English"]
    code = raw.get("primary_language_code")
    if code not in LANGUAGE_NAMES:
        code = next((k for k, v in LANGUAGE_NAMES.items() if v == langs[0] and k != "en"), "en")
    mixed = bool(raw.get("code_mixed")) or len(langs) > 1
    return {
        "detected_languages": langs,
        "language_codes": [k for l in langs for k, v in LANGUAGE_NAMES.items() if v == l],
        "primary_language": code,
        "label": " + ".join(langs) + (" (code-mixed)" if mixed else ""),
        "code_mixed": mixed,
        "original_statement": text,  # always the verbatim input, never the model's copy
        "english_interpretation": str(raw.get("english_interpretation", "")).strip(),
        "glossed_terms": [g for g in raw.get("glossed_terms", []) if isinstance(g, dict)][:20],
        "unclear_phrases": [str(u) for u in raw.get("unclear_phrases", [])][:10],
        "interpretation_note": "Gemini interpretation. Verify against the original statement.",
        "engine": "gemini",
    }


def _normalize_report(raw, prev_report, caller_text, turn_index):
    """Map Gemini's extraction onto the canonical report and verify every evidence quote."""
    if not isinstance(raw, dict):
        raise ValueError("extraction: not an object")
    r = rules.empty_report()
    flags = []

    def check(ev, label):
        ok = evidence_supported(ev, caller_text)
        if not ok:
            flags.append(label)
        return ok

    it = raw.get("incident_type") or {}
    if it.get("value"):
        ok = check(it.get("evidence"), "Incident type")
        r["incident_type"] = {"value": str(it["value"]), "evidence": it.get("evidence"),
                              "confidence": _conf(it.get("confidence")) if ok else "Low",
                              "status": "Caller-reported" if ok else "Evidence not found in caller's words",
                              "evidence_verified": ok}

    loc = raw.get("location") or {}
    prev_loc = prev_report["location"]
    r["location"]["landmarks"] = []
    for l in loc.get("landmarks") or []:
        if not isinstance(l, dict) or not l.get("name"):
            continue
        ok = check(l.get("evidence"), f"Landmark '{l['name']}'")
        r["location"]["landmarks"].append({
            "name": str(l["name"]), "type": str(l.get("type") or l["name"]).lower(),
            "named": bool(l.get("named")), "evidence": l.get("evidence"),
            "evidence_verified": ok, "turn": turn_index,
        })
    r["location"]["roads"] = [x for x in (loc.get("roads") or []) if isinstance(x, dict) and x.get("name")]
    if loc.get("description"):
        ok = check(loc.get("evidence"), "Location description")
        r["location"]["description"] = str(loc["description"])
        r["location"]["evidence"] = loc.get("evidence")
        r["location"]["confidence"] = _conf(loc.get("confidence")) if ok else "Low"
        r["location"]["source"] = "Caller description"
    for k in ("latitude", "longitude", "accuracy_m", "exact_address"):
        r["location"][k] = prev_loc.get(k)

    vc = raw.get("victim_count") or {}
    val = vc.get("value")
    if isinstance(val, (int, float)) and val > 0:
        ok = check(vc.get("evidence"), "Victim count")
        r["victim_count"] = {"value": int(val), "minimum": None, "evidence": vc.get("evidence"),
                             "confidence": _conf(vc.get("confidence")) if ok else "Low",
                             "status": "Caller-reported" if ok else "Evidence not found in caller's words",
                             "evidence_verified": ok}
    elif isinstance(vc.get("minimum"), (int, float)) and vc["minimum"] > 0:
        r["victim_count"].update({"minimum": int(vc["minimum"]), "evidence": vc.get("evidence"),
                                  "confidence": "Low",
                                  "status": f"Incomplete (at least {int(vc['minimum'])} person mentioned)"})

    for i in raw.get("reported_injuries") or []:
        if not isinstance(i, dict) or not i.get("description"):
            continue
        ok = check(i.get("evidence"), f"Injury '{i['description']}'")
        r["reported_injuries"].append({
            "kind": i.get("kind") if i.get("kind") in INJURY_KINDS else "general",
            "description": str(i["description"]), "subject": i.get("subject"),
            "evidence": i.get("evidence"), "confidence": _conf(i.get("confidence")) if ok else "Low",
            "evidence_verified": ok, "turn": turn_index,
        })

    vehs = [v for v in raw.get("vehicles") or [] if isinstance(v, dict) and v.get("value")]
    if vehs:
        verified = [check(v.get("evidence"), f"Vehicle '{v['value']}'") for v in vehs]
        r["vehicles"] = {"value": [str(v["value"]) for v in vehs],
                         "evidence": [v.get("evidence") for v in vehs],
                         "confidence": "High" if all(verified) else "Low",
                         "status": "Caller-reported"}

    hz = raw.get("immediate_hazards") or {}
    hz_list = []
    for h in hz.get("value") or []:
        if isinstance(h, dict) and h.get("description"):
            ok = check(h.get("evidence"), f"Hazard '{h['description']}'")
            hz_list.append({"description": str(h["description"]), "evidence": h.get("evidence"),
                            "confidence": _conf(h.get("confidence")) if ok else "Low",
                            "evidence_verified": ok, "turn": turn_index})
    status = hz.get("status")
    r["immediate_hazards"] = {
        "value": hz_list,
        "status": "Reported" if hz_list else (status if status == "None reported by caller" else "Unknown"),
        "evidence": hz.get("evidence"),
    }
    for key in ("caller_observations", "additional_information"):
        r[key] = [{"description": str(o["description"]), "evidence": o.get("evidence")}
                  for o in raw.get(key) or [] if isinstance(o, dict) and o.get("description")]
    return r, flags


def diff_reports(prev, new, latest_text, turn_index):
    """Deterministic contradiction check between consecutive reports (safety net)."""
    changes = []

    def add(field, a, b, ea, eb):
        changes.append({"field": field, "previous_value": a, "new_value": b, "previous_evidence": ea,
                        "new_evidence": eb, "turn": turn_index})

    a, b = prev["incident_type"]["value"], new["incident_type"]["value"]
    if a and b and a != b and a != "Accident (type not specified)" and b != "Accident (type not specified)":
        add("incident_type", a, b, prev["incident_type"]["evidence"], new["incident_type"]["evidence"])
    a, b = prev["victim_count"]["value"], new["victim_count"]["value"]
    if a is not None and b is not None and a != b:
        add("victim_count", a, b, prev["victim_count"]["evidence"], new["victim_count"]["evidence"])
    pa, pb = prev["location"], new["location"]
    ta = {l["type"] for l in pa["landmarks"]}
    tb = {l["type"] for l in pb["landmarks"]}
    if ta and tb and not (ta & tb):
        add("location", pa["description"], pb["description"], pa["evidence"], pb["evidence"])
    return changes


# ------------------------------------------------------------------ guards

def _field_satisfied(key, report, state):
    fix = state.get("location_fix") or {}
    kinds = {i["kind"] for i in report["reported_injuries"]}
    # A value whose evidence was not found in the caller's words does not count as answered.
    if key == "emergency_type":
        return bool(report["incident_type"]["value"]) and report["incident_type"].get("evidence_verified") is not False
    if key in ("location_landmark", "landmark_name", "location_verify"):
        return fix.get("status") in ("Exact", "Operator-confirmed")
    if key == "consciousness":
        return bool(kinds & {"unresponsive", "responsive", "not_breathing"})
    if key == "victim_count":
        return report["victim_count"]["value"] is not None and report["victim_count"].get("evidence_verified") is not False
    if key == "hazards":
        return report["immediate_hazards"]["status"] != "Unknown"
    if key == "vehicles":
        return bool(report["vehicles"]["value"])
    return False


def _apply_location_fix(report, fix):
    loc = report["location"]
    if not fix:
        loc.update({"latitude": None, "longitude": None, "accuracy_m": None, "exact_address": None})
        loc["status"] = "Unconfirmed"
        if loc["description"]:
            loc["source"] = "Caller description"
        return
    loc.update({
        "latitude": fix.get("lat"), "longitude": fix.get("lon"), "accuracy_m": fix.get("accuracy_m"),
        "exact_address": fix.get("address") if fix.get("status") in ("Exact", "Operator-confirmed") else None,
        "source": fix.get("source"), "status": fix.get("status"),
        "map_label": fix.get("label"), "candidate_address": fix.get("address"),
        "photo": fix.get("photo"),
    })
    loc["confidence"] = {"Exact": "High", "Operator-confirmed": "High"}.get(fix.get("status"), "Medium")


def _classify_operator_line(text):
    for kind, pat, _ in rules.INJURY_PATTERNS:
        if pat.search(text):
            return kind
    return "operator"


def _apply_operator_edits(state, report):
    """Operator edits win. Returns alerts when a newer AI value disagrees with an edit."""
    alerts = []
    for field, e in state["operator_edits"].items():
        action, value = e["action"], e.get("value")
        status = {"confirm": "Operator-confirmed", "edit": "Operator-edited",
                  "unknown": "Marked unknown by operator"}[action]
        if field == "incident_type":
            ai = report["incident_type"]["value"]
            if action == "edit" and ai and ai != value and e.get("ai_value_at_edit") != ai:
                alerts.append(f"Caller's latest words suggest incident type '{ai}', but the operator set '{value}'.")
            if action == "confirm":
                value = e.get("value", ai)
            report["incident_type"] = {"value": None if action == "unknown" else value,
                                       "evidence": "Operator entry" if action == "edit" else report["incident_type"]["evidence"],
                                       "confidence": "Operator" if action != "unknown" else "Unknown",
                                       "status": status}
        elif field == "victim_count":
            ai = report["victim_count"]["value"]
            if action in ("edit", "confirm") and ai is not None and value is not None and ai != value \
                    and e.get("ai_value_at_edit") != ai:
                alerts.append(f"Caller now indicates {ai} victims; operator value is {value}. Re-confirm.")
            report["victim_count"].update({"value": None if action == "unknown" else value,
                                           "status": status, "confidence": "Operator" if action != "unknown" else "Unknown"})
            if action == "edit":
                report["victim_count"]["evidence"] = "Operator entry"
        elif field == "location_description":
            report["location"]["description"] = None if action == "unknown" else value
            report["location"]["description_status"] = status
        elif field == "vehicles":
            report["vehicles"] = {"value": [] if action == "unknown" else list(value or []),
                                  "evidence": ["Operator entry"] if action == "edit" else report["vehicles"]["evidence"],
                                  "confidence": "Operator", "status": status}
        elif field == "reported_injuries":
            if action == "unknown":
                report["reported_injuries"] = []
            elif action == "edit":
                report["reported_injuries"] = [
                    {"kind": _classify_operator_line(v), "description": v, "subject": None,
                     "evidence": "Operator entry", "confidence": "Operator"} for v in value or []]
            report["injuries_status"] = status
        elif field == "immediate_hazards":
            if action == "unknown":
                report["immediate_hazards"] = {"value": [], "status": status, "evidence": None}
            elif action == "edit":
                report["immediate_hazards"] = {
                    "value": [{"description": v, "evidence": "Operator entry", "confidence": "Operator"}
                              for v in value or []],
                    "status": status if value else "None reported by caller", "evidence": "Operator entry"}
            else:
                report["immediate_hazards"]["status"] = (status if report["immediate_hazards"]["value"]
                                                         else "None reported by caller")
    return alerts


# ------------------------------------------------------------------ main entry points

def _refresh_derived(state, turn_index=None, use_gemini=False):
    """Recompute location overlay, operator overrides, missing info, question, priority."""
    report = state["report"]
    _apply_location_fix(report, state.get("location_fix"))
    state["operator_alerts"] = _apply_operator_edits(state, report)

    def g_missing():
        raw = generate_json(PROMPT_3_MISSING, json.dumps({
            "report": report, "location_fix": state.get("location_fix"),
            "conversation": _conversation_for_prompt(state)}, ensure_ascii=False))
        items = []
        for it in raw.get("missing_information", []):
            if isinstance(it, dict) and it.get("key") in QUESTION_KEYS:
                items.append({"key": it["key"], "field": str(it.get("field") or it["key"]),
                              "reason": str(it.get("reason") or ""),
                              "priority": it.get("priority") if it.get("priority") in
                              ("Critical", "High", "Medium", "Moderate") else "High"})
        return items

    if use_gemini and config.gemini_enabled():
        missing, _ = _run_stage(state, turn_index, "3 · Missing information", g_missing,
                                lambda: rules.missing_information(report, state))
    else:
        t0 = time.time()
        missing = rules.missing_information(report, state)
        if turn_index is not None:
            _log(state, turn_index, "3 · Missing information", "demo-rules", True, None, t0)
    # Guards: never list something already provided, or a field the operator marked unknown.
    marked_unknown = {k for f, e in state["operator_edits"].items() if e["action"] == "unknown"
                      for k in FIELD_TO_QUESTION.get(f, [])}
    seen = set()
    # Fields the operator marked unknown are settled: the caller cannot supply them.
    operator_unknown = {k for f, e in state["operator_edits"].items() if e["action"] == "unknown"
                        for k in FIELD_TO_QUESTION.get(f, [])}
    state["missing"] = [m for m in missing if not _field_satisfied(m["key"], report, state)
                        and m["key"] not in operator_unknown
                        and m["key"] not in marked_unknown
                        and not (m["key"] in seen or seen.add(m["key"]))]

    lang = state.get("primary_language", "en")

    def g_question():
        raw = generate_json(PROMPT_4_QUESTION, json.dumps({
            "conversation": _conversation_for_prompt(state),
            "missing_information": state["missing"],
            "caller_language_code": lang,
            "already_asked_keys": state["asked_keys"], "skipped_keys": state["skipped_keys"],
        }, ensure_ascii=False))
        q = raw.get("question")
        if not q:
            return None
        allowed = {m["key"] for m in state["missing"]} - set(state["asked_keys"]) - set(state["skipped_keys"])
        if q.get("key") not in allowed or not q.get("text_english"):
            raise ValueError("question targets a field that is not missing or was already asked")
        m = next(m for m in state["missing"] if m["key"] == q["key"])
        return {"key": q["key"], "target_field": m["field"], "text_english": str(q["text_english"]),
                "text_local": q.get("text_local") if lang != "en" else None, "language": lang,
                "reason": str(q.get("reason") or m["reason"]), "priority": m["priority"], "engine": "gemini"}

    if use_gemini and config.gemini_enabled() and state["missing"]:
        q, _ = _run_stage(state, turn_index, "4 · Follow-up question", g_question,
                          lambda: rules.next_question(state["missing"], state, lang))
    else:
        t0 = time.time()
        q = rules.next_question(state["missing"], state, lang)
        if turn_index is not None:
            _log(state, turn_index, "4 · Follow-up question", "demo-rules", True, None, t0)
    state["next_question"] = q
    state["priority"] = rules.priority_indicators(report)
    return state


def process_statement(state, text, source="text", language_hint=None, original_text=None):
    text = (text or "").strip()
    if not text:
        raise ValueError("Statement is empty.")
    if state["status"] != "Open":
        raise ValueError("Incident is closed.")
    turn_index = len(state["turns"])
    hint = language_hint or state.get("language_hint")
    last_q = next((t.get("question_key") for t in reversed(state["turns"]) if t["speaker"] == "operator"), None)
    if state["turns"] and state["turns"][-1]["speaker"] == "caller":
        last_q = None  # the latest operator question has already been answered

    turn = {"index": turn_index, "speaker": "caller", "text": text, "source": source, "ts": _now(),
            "original_text": original_text or text}
    state["turns"].append(turn)

    # Stage 1: multilingual understanding
    und, _ = _run_stage(
        state, turn_index, "1 · Multilingual understanding",
        lambda: _normalize_understanding(
            generate_json(PROMPT_1_UNDERSTANDING, json.dumps(
                {"caller_statement": text, "language_hint": hint}, ensure_ascii=False)), text),
        lambda: rules.understand(text, hint),
    )
    turn["understanding"] = und
    if und["primary_language"] != "en" or not state["turns"][:-1]:
        state["primary_language"] = und["primary_language"]

    # Stage 2: extraction (+ deterministic diff for contradictions)
    prev = copy.deepcopy(state["report"])
    caller_text = _caller_text(state)
    evidence_flags = []

    def g_extract():
        raw = generate_json(PROMPT_2_EXTRACTION, json.dumps({
            "conversation": _conversation_for_prompt(state),
            "english_interpretations": {t["index"]: t.get("understanding", {}).get("english_interpretation")
                                        for t in state["turns"] if t["speaker"] == "caller"},
        }, ensure_ascii=False))
        rep, flags = _normalize_report(raw, prev, caller_text, turn_index)
        evidence_flags.extend(flags)
        return rep, diff_reports(prev, rep, text, turn_index)

    def r_extract():
        ex = rules.extract_turn(text, last_q)
        # Also scan the English interpretation so glossed regional words are understood.
        interp = und.get("english_interpretation", "")
        if interp and interp != text and not interp.startswith("[Demo"):
            ex2 = rules.extract_turn(interp, last_q)
            for k in ("incident_type", "victim_count", "minimum_people", "hazards_none"):
                ex[k] = ex[k] or ex2[k]
            for k in ("landmarks", "vehicles", "injuries", "hazards", "observations", "road_mentions"):
                if not ex[k]:
                    ex[k] = ex2[k]
        return rules.merge_turn(prev, ex, turn_index)

    (report, changes), _ = _run_stage(state, turn_index, "2 · Structured extraction", g_extract, r_extract)
    report["evidence_flags"] = evidence_flags

    # Stage 5: contradiction detection (LLM) merged with the deterministic diff
    def g_contra():
        raw = generate_json(PROMPT_5_CONTRADICTION, json.dumps({
            "latest_caller_statement": text,
            "previous_extraction": {k: prev[k] for k in ("incident_type", "location", "victim_count",
                                                         "reported_injuries", "vehicles", "immediate_hazards")},
            "conversation": _conversation_for_prompt(state),
        }, ensure_ascii=False))
        out = []
        for c in raw.get("contradictions", []):
            if isinstance(c, dict) and c.get("field"):
                out.append({"field": c["field"], "previous_value": c.get("previous_value"),
                            "new_value": c.get("new_value"), "previous_evidence": c.get("previous_evidence"),
                            "new_evidence": c.get("new_evidence"), "turn": turn_index,
                            "llm_type": c.get("type")})
        return out

    if state["turns"][:-1]:
        llm_changes, _ = _run_stage(state, turn_index, "5 · Contradiction detection", g_contra, lambda: [])
    else:
        llm_changes = []
    merged = {c["field"]: c for c in changes}
    for c in llm_changes:
        merged.setdefault(c["field"], c)
    is_correction = rules.has_correction_marker(text)
    for c in merged.values():
        ctype = c.get("llm_type") if c.get("llm_type") in ("Correction", "Conflict") else (
            "Correction" if is_correction else "Conflict")
        if ctype == "Correction" and not is_correction and c.get("llm_type") is None:
            ctype = "Conflict"
        state["contradictions"].append({
            "id": len(state["contradictions"]),
            "field": c["field"], "previous_value": c["previous_value"], "new_value": c["new_value"],
            "previous_evidence": c["previous_evidence"], "new_evidence": c["new_evidence"],
            "type": ctype, "turn": turn_index,
            "status": "Updated by caller" if ctype == "Correction" else "Unresolved",
            "operator_attention": ("Confirm with the caller if any uncertainty remains."
                                   if ctype == "Correction" else
                                   "Conflicting statements. Confirm with the caller; neither value is assumed."),
        })
        state["field_history"].setdefault(c["field"], []).append(
            {"value": c["previous_value"], "evidence": c["previous_evidence"], "superseded_at_turn": turn_index})
        if ctype == "Conflict":
            # Mark the field as uncertain instead of quietly picking a side.
            if c["field"] == "victim_count":
                report["victim_count"]["status"] = "Conflicting reports. Operator to confirm"
                report["victim_count"]["confidence"] = "Low"
            elif c["field"] == "location":
                report["location"]["confidence"] = "Low"
                report["location"]["conflict"] = True
            elif c["field"] == "incident_type":
                report["incident_type"]["status"] = "Conflicting reports. Operator to confirm"
                report["incident_type"]["confidence"] = "Low"

    state["report"] = report
    _refresh_derived(state, turn_index, use_gemini=True)
    return state


def mark_question(state, action, key=None):
    q = state.get("next_question")
    if not q or (key and q["key"] != key):
        raise ValueError("No matching suggested question.")
    if action == "asked":
        state["asked_keys"].append(q["key"])
        text = q["text_local"] or q["text_english"]
        state["turns"].append({"index": len(state["turns"]), "speaker": "operator", "text": text,
                               "text_english": q["text_english"], "question_key": q["key"],
                               "source": "suggested question", "ts": _now()})
    elif action == "skip":
        state["skipped_keys"].append(q["key"])
    else:
        raise ValueError("action must be 'asked' or 'skip'")
    _refresh_derived(state)
    return state


def operator_field(state, field, action, value=None):
    if field not in FIELD_TO_QUESTION:
        raise ValueError(f"Unknown field '{field}'.")
    if action not in ("confirm", "edit", "unknown"):
        raise ValueError("action must be confirm, edit, or unknown")
    rep = state["report"]
    if field == "victim_count" and action == "edit":
        try:
            value = int(value)
            if value < 0:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("Victim count must be a whole number.")
    if field in ("vehicles", "reported_injuries", "immediate_hazards") and action == "edit":
        if isinstance(value, str):
            value = [v.strip() for v in re.split(r"[\n,]", value) if v.strip()]
    if field in ("incident_type", "location_description") and action == "edit":
        value = (value or "").strip() or None
        if value is None:
            raise ValueError("Enter a value or use 'Mark unknown'.")
    ai_value = {"incident_type": rep["incident_type"]["value"],
                "victim_count": rep["victim_count"]["value"]}.get(field)
    if action == "confirm":
        value = {"incident_type": rep["incident_type"]["value"], "victim_count": rep["victim_count"]["value"],
                 "location_description": rep["location"]["description"],
                 "vehicles": rep["vehicles"]["value"]}.get(field)
    state["operator_edits"][field] = {"action": action, "value": value, "ts": _now(),
                                      "ai_value_at_edit": ai_value}
    if action == "unknown":
        for k in FIELD_TO_QUESTION[field]:
            if k not in state["skipped_keys"]:
                state["skipped_keys"].append(k)
    _refresh_derived(state)
    return state


def resolve_contradiction(state, cid, choice, custom=None):
    try:
        c = state["contradictions"][int(cid)]
    except (IndexError, ValueError, TypeError):
        raise ValueError("Contradiction not found.")
    value = {"previous": c["previous_value"], "new": c["new_value"]}.get(choice, custom)
    if value in (None, ""):
        raise ValueError("Choose previous, new, or provide a value.")
    c["status"] = "Resolved by operator"
    c["resolved_value"] = value
    field = {"location": "location_description", "victim_count": "victim_count",
             "incident_type": "incident_type"}.get(c["field"])
    if field:
        operator_field(state, field, "edit", value)
    else:
        _refresh_derived(state)
    return state


def _human_age(minutes):
    if minutes < 90:
        return f"{minutes} minutes"
    if minutes < 48 * 60:
        return f"{round(minutes / 60)} hours"
    return f"{round(minutes / 1440)} days"


def set_location(state, payload):
    action = payload.get("action", "set")
    if action == "clear":
        state["location_fix"] = None
    elif action == "confirm":
        if not state.get("location_fix"):
            raise ValueError("No location to confirm.")
        state["location_fix"]["status"] = "Operator-confirmed"
        state["location_fix"]["confirmed"] = True
    else:
        source = payload.get("source")
        if source not in ("GPS", "Photo geotag", "Typed coordinates", "Manual pin", "Landmark candidate",
                          "Manual entry"):
            raise ValueError("Unknown location source.")
        lat, lon = payload.get("lat"), payload.get("lon")
        if source != "Manual entry":
            try:
                lat, lon = float(lat), float(lon)
            except (TypeError, ValueError):
                raise ValueError("Latitude and longitude are required.")
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError("Coordinates are out of range.")
        acc = payload.get("accuracy_m")
        acc = float(acc) if acc not in (None, "") else None
        if source == "GPS":
            status = "Exact" if acc is not None and acc <= 100 else "Approximate"
        else:
            status = "Approximate"
        label = {
            "GPS": "Device GPS (caller permission granted)",
            "Manual pin": "Pin placed by operator",
            "Landmark candidate": "Possible landmark match. Not a verified caller location",
            "Manual entry": "Location typed by operator",
            "Photo geotag": "Where the caller's photo was taken. Confirm the caller is still there",
            "Typed coordinates": "Coordinates typed by the operator (e.g. from a photo stamp). Check for typos",
        }[source]
        photo = payload.get("photo") if source == "Photo geotag" else None
        if photo and photo.get("method", "").startswith("stamp"):
            label = photo["method_label"] + ". It shows where the photo was taken"
        if photo:
            age = photo.get("age_minutes")
            if age is None:
                label += ". Photo time unknown"
            elif age > 30:
                label = (f"Photo was taken about {_human_age(age)} ago, so it may not show where the "
                         "caller is now. Confirm with the caller")
        state["location_fix"] = {
            "source": source, "lat": lat, "lon": lon, "accuracy_m": acc,
            "address": (payload.get("address") or "").strip() or None, "status": status,
            "label": label, "confirmed": False, "ts": _now(),
            "photo": photo,
        }
        if source == "Manual entry" and not state["location_fix"]["address"]:
            raise ValueError("Enter the approximate location text.")
    state["location_history"].append(copy.deepcopy(state.get("location_fix")) or {"action": "cleared", "ts": _now()})
    _refresh_derived(state)
    return state


# ------------------------------------------------------------------ final report (stage 6)

def _facts(state):
    rep = state["report"]
    facts = []

    def src(status):
        return "Operator" if status and status.startswith("Operator") else "Caller"

    it = rep["incident_type"]
    if it["value"]:
        facts.append({"label": "Emergency type", "value": it["value"], "source": src(it["status"]),
                      "evidence": it["evidence"], "confidence": it["confidence"]})
    loc = rep["location"]
    if loc["description"]:
        facts.append({"label": "Location (described)", "value": loc["description"],
                      "source": src(loc.get("description_status")), "evidence": loc["evidence"],
                      "confidence": loc["confidence"]})
    if loc.get("latitude") is not None:
        facts.append({"label": "Location (map)", "value": f"{loc['latitude']:.5f}, {loc['longitude']:.5f}"
                      + (f" ±{int(loc['accuracy_m'])} m" if loc.get("accuracy_m") else ""),
                      "source": loc["source"], "evidence": loc.get("candidate_address"),
                      "confidence": loc["status"]})
    ph = loc.get("photo")
    if ph and loc.get("source") == "Photo geotag":
        when = ph.get("captured_at") or ph.get("stamp_datetime") or "time unknown"
        facts.append({"label": "Photo geotag", "value": f"Photo taken {when}"
                      + (f" ({_human_age(ph['age_minutes'])} before upload)" if ph.get("age_minutes") is not None else ""),
                      "source": ph.get("method_label", "Photo EXIF"),
                      "evidence": ph.get("stamp_coordinates") or ph.get("device") or ph.get("filename"),
                      "confidence": loc["status"]})
    vc = rep["victim_count"]
    if vc["value"] is not None:
        facts.append({"label": "Victim count", "value": str(vc["value"]), "source": src(vc["status"]),
                      "evidence": vc["evidence"], "confidence": vc["confidence"]})
    for i in rep["reported_injuries"]:
        facts.append({"label": "Reported condition", "value": i["description"],
                      "source": "Operator" if i["evidence"] == "Operator entry" else "Caller",
                      "evidence": i["evidence"], "confidence": i["confidence"]})
    if rep["vehicles"]["value"]:
        facts.append({"label": "Vehicles", "value": ", ".join(rep["vehicles"]["value"]),
                      "source": src(rep["vehicles"]["status"]), "evidence": "; ".join(e for e in rep["vehicles"]["evidence"] if e),
                      "confidence": rep["vehicles"]["confidence"]})
    for h in rep["immediate_hazards"]["value"]:
        facts.append({"label": "Hazard", "value": h["description"],
                      "source": "Operator" if h["evidence"] == "Operator entry" else "Caller",
                      "evidence": h["evidence"], "confidence": h["confidence"]})
    if rep["immediate_hazards"]["status"] == "None reported by caller":
        facts.append({"label": "Hazards", "value": "None reported by caller", "source": "Caller",
                      "evidence": rep["immediate_hazards"]["evidence"], "confidence": "Medium"})
    for o in rep["caller_observations"]:
        facts.append({"label": "Caller observation", "value": o["description"], "source": "Caller",
                      "evidence": o["evidence"], "confidence": "Medium"})
    return facts


def build_final_report(state):
    rep = state["report"]
    facts = _facts(state)
    loc = rep["location"]
    location_status = (f"{loc['status']} · source: {loc['source'] or 'none'}"
                       + (f" · {loc.get('map_label')}" if loc.get("map_label") else ""))
    if loc["status"] == "Unconfirmed":
        location_status = "UNCONFIRMED. " + (f"Caller description only: {loc['description']}" if loc["description"]
                                             else "No location information.")
    contradictions = [
        f"{c['field'].replace('_', ' ').title()}: '{c['previous_value']}' → '{c['new_value']}' "
        f"({c['type']}; {c['status']}" + (f"; resolved as '{c['resolved_value']}'" if c.get("resolved_value") else "") + ")"
        for c in state["contradictions"]]
    uncertain = [f"{f['label']}: {f['value']} (confidence {f['confidence']})" for f in facts
                 if f["confidence"] in ("Low",)]
    uncertain += [f"Evidence not found verbatim for: {x}" for x in rep.get("evidence_flags", [])]
    uncertain += state.get("operator_alerts", [])
    report = {
        "incident_id": state["id"],
        "generated_at": _now(),
        "mode": state["mode"],
        "languages": list(dict.fromkeys(l for t in state["turns"] if t["speaker"] == "caller"
                                     for l in t.get("understanding", {}).get("detected_languages", []))),
        "summary": None,
        "summary_engine": None,
        "facts": facts,
        "uncertain": uncertain,
        "missing": [f"{m['field']}: {m['reason']} ({m['priority']})" for m in state["missing"]],
        "location_status": location_status,
        "contradictions": contradictions,
        "indicators": [f"{i['level']}: {i['label']}" for i in state["priority"]["indicators"]],
        "overall_indicator": state["priority"]["level"],
        "ai_suggestions": ([f"Suggested next question: {state['next_question']['text_english']}"]
                           if state.get("next_question") else []),
        "transcript": [{"speaker": t["speaker"], "text": t["text"],
                        "english": t.get("understanding", {}).get("english_interpretation") or t.get("text_english")}
                       for t in state["turns"]],
        "disclaimer": ("Prepared by an AI assistant for a human emergency operator. Indicators are preliminary "
                       "information flags, not medical diagnoses or dispatch decisions. The operator retains "
                       "decision-making authority."),
    }

    def template_summary():
        parts = []
        it = rep["incident_type"]["value"] or "Emergency of unstated type"
        desc = loc["description"] or ""
        desc = desc[0].lower() + desc[1:] if desc.startswith("Near ") else desc
        parts.append(f"{it} reported" + (f", {desc}" if desc else "") + ".")
        vc = rep["victim_count"]["value"]
        if vc is not None:
            parts.append(f"{vc} {'person' if vc == 1 else 'people'} reported involved.")
        elif rep["victim_count"]["minimum"]:
            parts.append("At least one person involved; total not stated.")
        conds = [i["description"] for i in rep["reported_injuries"]]
        if conds:
            parts.append("Reported: " + "; ".join(conds) + ".")
        parts.append(f"Location {loc['status'].lower()}.")
        return " ".join(parts)

    def g_summary():
        raw = generate_json(PROMPT_6_REPORT, json.dumps({
            "conversation": _conversation_for_prompt(state), "reviewed_incident": {
                k: report[k] for k in ("facts", "uncertain", "missing", "location_status",
                                       "contradictions", "indicators")}}, ensure_ascii=False))
        s = str(raw.get("summary") or "").strip()
        if not s:
            raise ValueError("empty summary")
        return s

    summary, engine = _run_stage(state, None, "6 · Final report", g_summary, template_summary)
    report["summary"] = summary
    report["summary_engine"] = "gemini" if engine == "gemini" else "template (demo rules)"
    state["final_report"] = report
    return report
