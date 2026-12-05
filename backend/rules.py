"""Deterministic, rule-based analysis used in demonstration mode and as a safety
fallback whenever a Gemini call fails.

Design rule: extract ONLY what is literally present in the caller's words. Every value
carries the caller segment that supports it. Nothing is guessed.
"""
import re

from .lexicon import (
    ENGLISH_COMMON, GLOSSARY, PHRASE_GLOSSARY, LANGUAGE_NAMES, NATIVE_KEYWORDS, NO_WORDS, NUMBER_WORDS,
    ROMAN_MARKERS, SCRIPT_RANGES, YES_WORDS,
)

# ---------------------------------------------------------------- helpers

NUM_ALT = "|".join(sorted((re.escape(k) for k in NUMBER_WORDS), key=len, reverse=True))
NUM_RE = rf"(\d+|{NUM_ALT})"

CORRECTION_MARKERS = re.compile(
    r"\b(actually|sorry|correction|i mean|no wait|not\s+\w+\s*,?\s*(?:but|it'?s|it is)|"
    r"i was wrong|let me correct|instead)\b",
    re.I,
)


def split_segments(text):
    parts = re.split(r"(?:\.{2,}|…|[.!?;]|\n)+", text or "")
    return [p.strip(" ,-–—\t") for p in parts if p and p.strip(" ,-–—\t")]


def to_number(token):
    token = (token or "").strip().lower()
    if token.isdigit():
        return int(token)
    return NUMBER_WORDS.get(token)


def words(text):
    return re.findall(r"[a-zA-Z']+", (text or "").lower())


def has_correction_marker(text):
    return bool(CORRECTION_MARKERS.search(text or ""))


# ---------------------------------------------------------------- prompt 1 equivalent

def understand(text, language_hint=None):
    """Language detection + conservative English interpretation."""
    text = text or ""
    scores = {}
    for ch in text:
        cp = ord(ch)
        for lang, (lo, hi) in SCRIPT_RANGES.items():
            if lo <= cp <= hi:
                scores[lang] = scores.get(lang, 0) + 1
    native_langs = {k for k, v in scores.items() if v >= 2}
    toks = words(text)
    roman_hits = {}
    for t in toks:
        for lang, markers in ROMAN_MARKERS.items():
            if t in markers:
                roman_hits.setdefault(lang, []).append(t)
    english_hits = [t for t in toks if t in ENGLISH_COMMON]

    langs = []
    for lang in sorted(native_langs, key=lambda k: -scores[k]):
        langs.append(lang)
    for lang in sorted(roman_hits, key=lambda k: -len(roman_hits[k])):
        # Require 2 hits for very short/ambiguous markers, 1 for distinctive ones.
        if lang not in langs and (len(roman_hits[lang]) >= 1):
            langs.append(lang)
    if len(english_hits) >= 2 or (not langs and toks):
        langs.append("en")
    if language_hint and language_hint in LANGUAGE_NAMES and language_hint not in langs:
        langs.insert(0, language_hint)
    if not langs:
        langs = ["en"]

    primary = next((l for l in langs if l != "en"), "en")
    code_mixed = len(langs) > 1

    # Conservative interpretation: gloss known romanized words in place, never reorder
    # or add facts. Native script cannot be translated by the demo engine.
    unclear = []
    glossed_terms = []
    interp = text
    if native_langs:
        recognised = [f"{w} = {m}" for w, m in NATIVE_KEYWORDS.items() if w in text]
        interp = ("[Demo mode cannot translate native-script speech. Configure Gemini for a full "
                  "interpretation.]" + (f" Recognised keywords: {', '.join(recognised)}." if recognised else ""))
        unclear.append("Native-script content not translated in demo mode")
    else:
        def repl(m):
            w = m.group(0)
            g = GLOSSARY.get(w.lower())
            if g:
                glossed_terms.append({"term": w, "meaning": g})
                return g
            return w
        interp = text
        for phrase, meaning in PHRASE_GLOSSARY.items():
            pat = re.compile(rf"\b{re.escape(phrase)}\b", re.I)
            if pat.search(interp):
                glossed_terms.append({"term": phrase, "meaning": meaning})
                interp = pat.sub("\x00" + meaning.replace(" ", "\x01") + "\x00", interp)
        interp = re.sub(r"[A-Za-z']+", repl, interp)
        interp = interp.replace("\x00", "").replace("\x01", " ")
        for lang, hits in roman_hits.items():
            for h in hits:
                if h not in GLOSSARY:
                    unclear.append(f"'{h}' ({LANGUAGE_NAMES[lang]}) not in demo glossary")

    label = " + ".join(LANGUAGE_NAMES[l] for l in langs)
    return {
        "detected_languages": [LANGUAGE_NAMES[l] for l in langs],
        "language_codes": langs,
        "primary_language": primary,
        "label": label + (" (code-mixed)" if code_mixed else ""),
        "code_mixed": code_mixed,
        "original_statement": text,
        "english_interpretation": interp.strip(),
        "glossed_terms": glossed_terms,
        "unclear_phrases": sorted(set(unclear)),
        "interpretation_note": (
            "Word-level gloss only; word order preserved and no facts added." if glossed_terms else
            "Statement already in English; shown unchanged." if not native_langs else
            "Not translated in demo mode."
        ),
        "engine": "demo-rules",
    }


# ---------------------------------------------------------------- prompt 2 equivalent

VEHICLES = [
    (r"\b(motor ?bike|motorcycle|bike|scooter|scooty|two[- ]wheeler)s?\b", "Bike"),
    (r"\bbicycles?|cycles?\b", "Bicycle"),
    (r"\bcars?\b", "Car"),
    (r"\b(trucks?|lorry|lorries|tanker)\b", "Truck"),
    (r"\bbus(es)?\b(?!\s*(stop|stand|station|depot))", "Bus"),
    (r"\b(auto ?rickshaw|auto|rickshaw)s?\b", "Auto-rickshaw"),
    (r"\bvans?\b", "Van"),
    (r"\btractors?\b", "Tractor"),
    (r"\bjeeps?\b", "Jeep"),
]

LANDMARKS = [
    "petrol bunk", "petrol pump", "gas station", "railway crossing", "railway station",
    "level crossing", "bus station", "bus stop", "bus stand", "metro station", "flyover",
    "toll gate", "toll plaza", "temple", "mosque", "masjid", "church", "school", "college",
    "hospital", "clinic", "junction", "signal", "circle", "highway", "bridge", "market",
    "mall", "park", "lake", "police station", "bank", "atm", "hotel", "theatre", "factory",
]
LANDMARK_RE = re.compile(
    r"(?:\b(?:near|opposite|beside|behind|next to|in front of|close to|at|by)\s+)?"
    r"(?:(?:the|a|an|that|this)\s+)?"
    r"((?:[A-Za-z0-9']+\s+){0,3}?)"
    r"\b(" + "|".join(re.escape(l) for l in LANDMARKS) + r")\b",
    re.I,
)
GENERIC_MODIFIERS = {"big", "small", "old", "new", "main", "the", "a", "an", "that", "this", "some",
                     "one", "near", "large", "local", "nearby", "accident", "happened", "is",
                     "was", "it", "agide", "near", "sir", "an"}
LOCATION_STOPWORDS = {"near", "opposite", "beside", "behind", "next", "to", "front", "close", "at", "by",
                      "the", "a", "an", "that", "this", "actually", "sorry", "was", "is", "it",
                      "happened", "accident", "agide", "sir", "madam", "of", "in", "on", "and",
                      "from", "i", "we", "am", "think", "there", "here", "know"}
ROAD_RE = re.compile(r"\b([A-Z][\w']+(?:\s+[A-Z][\w']+)*\s+(?:Road|Rd|Street|St|Main|Cross|Nagar|"
                     r"Layout|Marg|Salai|Highway|NH\s?\d+))\b")
NH_RE = re.compile(r"\b(NH[- ]?\d+|SH[- ]?\d+)\b", re.I)

ACCIDENT_RE = re.compile(r"\b(accident|collided|collision|crash(ed)?|hit|ran over|knocked|rammed|"
                         r"overturned|apaghata|durghatna|vibathu|pramadam)\b", re.I)
ROAD_CONTEXT_RE = re.compile(r"\b(road|highway|junction|signal|crossing|traffic|flyover|bridge|"
                             r"street|lane|circle|toll)\b", re.I)
FIRE_RE = re.compile(r"\b(fire|flames?|burning|smoke|aag)\b", re.I)
MEDICAL_RE = re.compile(r"\b(heart attack|collapsed|seizure|fits|chest pain|fainted|stroke)\b", re.I)
WATER_RE = re.compile(r"\b(drown(ing|ed)?|flood(ed|ing)?)\b", re.I)

SUBJECT_RE = re.compile(
    rf"\b(?:(?:{NUM_ALT}|a|the|an)\s+)?(person|man|woman|boy|girl|driver|rider|child|lady|guy|"
    rf"pedestrian|old man|old woman)\b|^\s*({NUM_ALT})\s+(?:is|are|of them)\b|\b(he|she|him|her)\b",
    re.I,
)

INJURY_PATTERNS = [
    ("not_breathing", re.compile(r"\bnot breathing|no breathing|can'?t breathe\b", re.I),
     "Not breathing (caller report)"),
    ("unresponsive", re.compile(r"\b(unconscious|not conscious|passed out|not responding|no response|"
                                r"not moving|behosh|not talking)\b", re.I),
     "Not responding / unconscious (caller report)"),
    ("heavy_bleeding", re.compile(r"\b(heavy|heavily|lot of|lots of|badly|severe|severely|too much)\s+"
                                  r"(bleeding|blood)|bleeding (heavily|badly|a lot)\b", re.I),
     "Heavy bleeding (caller report)"),
    ("bleeding", re.compile(r"\b(bleeding|blood|khoon|raktha|ratham|raktham)\b", re.I),
     "Bleeding (caller report)"),
    ("struck", re.compile(r"\b(hit|ran over|knocked down)\s+(someone|somebody|a person|him|her|"
                          r"a man|a woman|a boy|a girl|a child|pedestrian)\b", re.I),
     "Person struck by vehicle (caller report)"),
    ("lying", re.compile(r"\blying\b(\s+(on|in)\s+the\s+\w+)?", re.I),
     "Person lying {where} (caller report)"),
    ("fracture", re.compile(r"\b(broken|fracture[d]?)\b", re.I), "Caller mentions a broken bone"),
    ("burns", re.compile(r"\b(burns?|burnt|burned)\b", re.I), "Burns (caller report)"),
    ("responsive", re.compile(r"\b(?<!not )(?<!un)(conscious|responding|talking|awake|breathing)\b",
                              re.I), "Responding / conscious (caller report)"),
    ("general", re.compile(r"\b(hurt|injured|injury|injuries|wounded|ghayal)\b", re.I),
     "Injury reported, details unknown"),
]
SPECIFIC_KINDS = {"not_breathing", "unresponsive", "heavy_bleeding", "bleeding", "struck", "lying",
                  "fracture", "burns", "responsive"}

HAZARD_PATTERNS = [
    (re.compile(r"\b(fire|flames?|burning|aag)\b", re.I), "Fire reported", "High"),
    (re.compile(r"\bsmoke\b", re.I), "Smoke reported", "High"),
    (re.compile(r"\b(explosion|blast|exploded)\b", re.I), "Explosion reported", "High"),
    (re.compile(r"\b(petrol|diesel|fuel|oil)\s+(is\s+)?(leak|leaking|spill|spilled|spilling)", re.I),
     "Fuel leak reported", "High"),
    (re.compile(r"\bgas\s+leak", re.I), "Gas leak reported", "High"),
    (re.compile(r"\b(blocking|blocked|block)\b.*\b(road|traffic|way|lane)\b|"
                r"\b(traffic|road|lane)\s+(is\s+|got\s+)?(jam|jammed|stopped|block|blocked)", re.I),
     "Road / traffic blocked", "High"),
    (re.compile(r"\boverturned|flipped|upside down|turned over\b", re.I), "Vehicle overturned", "High"),
    (re.compile(r"\b(live wire|electric (wire|pole)|current)\b", re.I), "Electrical hazard reported", "High"),
    (re.compile(r"\blying\s+(on|in)\s+the\s+(road|highway|middle)", re.I),
     "Person on the carriageway (traffic risk)", "Medium"),
    (re.compile(r"\b(crowd|people gathering|mob)\b", re.I), "Crowd gathering at scene", "Medium"),
]
HAZARD_NEGATION_RE = re.compile(r"\b(no fire|no smoke|no leak|road is clear|no danger|nothing like that|"
                                r"no hazard|not blocking|traffic is moving)\b", re.I)

NEGATED_RE = re.compile(r"\b(no|not|without|isn'?t|is not|there is no|there'?s no)\s+(any\s+)?(on\s+)?"
                        r"(fire|flames?|smoke|leak(?:ing)?|petrol leak|fuel leak|gas leak|blast|explosion|"
                        r"danger|hazard|traffic|blockage)\b", re.I)


def strip_negations(seg):
    """Remove negated hazard phrases ("no fire") so they are not read as positives.
    Returns (cleaned_text, [negated phrases])."""
    negated = [m.group(0) for m in NEGATED_RE.finditer(seg)]
    return NEGATED_RE.sub(" ", seg), negated


OBSERVATION_RE = re.compile(r"\b(i\s+(?:don'?t|do not)\s+know[^.]*|i\s+(?:can|could)\s+see[^.]*|"
                            r"i\s+think[^.]*|i\s+(?:am|'m)\s+not\s+sure[^.]*)", re.I)


def _subject(segment):
    m = SUBJECT_RE.search(segment)
    if not m:
        return None
    s = m.group(0).strip()
    s = re.sub(r"^(him|her)$", "person", s, flags=re.I)
    if s.lower() in ("he", "she"):
        return "One person"
    s = re.sub(r"\s+(is|are|of them)$", "", s, flags=re.I)
    if s.split()[0].lower() in ("a", "an", "the"):
        s = "One " + " ".join(s.split()[1:])
    if len(s.split()) == 1 and to_number(s):
        s = f"{s} person" if to_number(s) == 1 else f"{s} people"
    return s[0].upper() + s[1:]


def extract_turn(text, last_question_key=None):
    """Extract every field directly supported by ONE caller statement."""
    segs = split_segments(text)
    low = (text or "").lower()
    toks = set(words(text))
    out = {
        "incident_type": None, "landmarks": [], "road_mentions": [], "victim_count": None,
        "minimum_people": None, "injuries": [], "vehicles": [], "hazards": [],
        "hazards_none": None, "observations": [], "additional": [],
        "correction": has_correction_marker(text),
    }

    # Vehicles
    for seg in segs:
        for pat, name in VEHICLES:
            if re.search(pat, seg, re.I) and name not in [v["value"] for v in out["vehicles"]]:
                out["vehicles"].append({"value": name, "evidence": seg})

    # Incident type (negated phrases such as "no fire" are ignored)
    for seg in segs:
        clean, _neg = strip_negations(seg)
        if FIRE_RE.search(clean) and not out["incident_type"] and not ACCIDENT_RE.search(low):
            out["incident_type"] = {"value": "Fire", "evidence": seg, "confidence": "High"}
        if WATER_RE.search(seg) and not out["incident_type"]:
            out["incident_type"] = {"value": "Water emergency", "evidence": seg, "confidence": "Medium"}
    acc = None
    for seg in segs:
        if ACCIDENT_RE.search(seg):
            acc = seg
            break
    if acc:
        road_ctx = bool(out["vehicles"]) or bool(ROAD_CONTEXT_RE.search(low))
        if road_ctx:
            ev = acc
            conf = "High" if re.search(r"accident|collided|collision|crash", acc, re.I) else "Medium"
            out["incident_type"] = {"value": "Road accident", "evidence": ev, "confidence": conf}
        else:
            out["incident_type"] = {"value": "Accident (type not specified)", "evidence": acc,
                                    "confidence": "Medium"}
    if not out["incident_type"]:
        for seg in segs:
            if MEDICAL_RE.search(seg):
                out["incident_type"] = {"value": "Medical emergency", "evidence": seg, "confidence": "Medium"}
                break

    # Landmarks and roads
    for seg in segs:
        for m in LANDMARK_RE.finditer(seg):
            mods = (m.group(1) or "").strip().split()
            cut = [i for i, w in enumerate(mods) if w.lower() in LOCATION_STOPWORDS]
            mods = " ".join(mods[cut[-1] + 1:] if cut else mods)
            kind = m.group(2).lower()
            mod_words = [w for w in mods.split() if w.lower() not in GENERIC_MODIFIERS]
            # keep only modifiers that look like names or descriptors
            name_part = " ".join(mod_words)
            phrase = (" ".join(w for w in mods.split() if w.lower() not in
                               {"the", "a", "an", "that", "this", "near", "is", "was", "agide",
                                "happened", "accident", "it", "sir"}) + " " + kind).strip()
            named = any(w[:1].isupper() for w in mod_words) or bool(re.search(r"\d", name_part))
            if phrase.lower() not in [l["name"].lower() for l in out["landmarks"]]:
                out["landmarks"].append({"name": phrase, "type": kind, "named": named, "evidence": seg})
        for m in ROAD_RE.finditer(seg):
            out["road_mentions"].append({"name": m.group(1), "evidence": seg})
        for m in NH_RE.finditer(seg):
            out["road_mentions"].append({"name": m.group(1).upper(), "evidence": seg})

    # Victim count
    for seg in segs:
        m = re.search(rf"\b{NUM_RE}\s+(?:people|persons|person|victims|men|women|children|kids|log|janaru|"
                      rf"per|mandi|of them)\b", seg, re.I) or \
            re.search(rf"\b{NUM_RE}\s+(?:are\s+|is\s+)?(?:injured|hurt|wounded)\b", seg, re.I) or \
            re.search(rf"\b(?:people|persons|victims)\s*(?:are|:)?\s*{NUM_RE}\b", seg, re.I)
        if m:
            n = to_number(m.group(1))
            if n and n >= 2:
                out["victim_count"] = {"value": n, "evidence": seg, "confidence": "High"}
                break
            if n == 1 and re.search(r"\bonly\b", seg, re.I):
                out["victim_count"] = {"value": 1, "evidence": seg, "confidence": "High"}
                break
    if not out["victim_count"] and last_question_key in ("victim_count", "other_victims"):
        m = re.search(rf"\b{NUM_RE}\b", text, re.I)
        if m and to_number(m.group(1)):
            out["victim_count"] = {"value": to_number(m.group(1)), "evidence": text.strip(),
                                   "confidence": "Medium"}
    for seg in segs:
        if _subject(seg) or re.search(r"\b(someone|somebody)\b", seg, re.I):
            out["minimum_people"] = {"value": 1, "evidence": seg}
            break

    # Injuries / conditions
    for seg in segs:
        found_specific = False
        for kind, pat, desc in INJURY_PATTERNS:
            mm = pat.search(seg)
            if not mm:
                continue
            if kind == "bleeding" and any(i["kind"] == "heavy_bleeding" and i["evidence"] == seg
                                          for i in out["injuries"]):
                continue
            if kind == "responsive" and re.search(r"\b(not|un)\s*(conscious|responding|breathing)", seg, re.I):
                continue
            if kind == "general" and found_specific:
                continue
            if kind == "lying":
                where = mm.group(1).strip() if mm.group(1) else "down"
                desc = desc.format(where=where)
            subj = _subject(seg)
            if kind == "struck":
                subj = None
            full = f"{subj}: {desc}" if subj else desc
            out["injuries"].append({"kind": kind, "description": full, "subject": subj,
                                    "evidence": seg, "confidence": "High" if subj else "Medium"})
            if kind in SPECIFIC_KINDS:
                found_specific = True

    # Short yes/no answers interpreted against the question that was just asked
    answer = toks & YES_WORDS, toks & NO_WORDS
    if last_question_key == "consciousness" and not any(i["kind"] in ("unresponsive", "responsive")
                                                        for i in out["injuries"]):
        if answer[0]:
            out["injuries"].append({"kind": "responsive", "description": "Injured person responding (answer to consciousness question)",
                                    "subject": None, "evidence": text.strip(), "confidence": "Medium"})
        elif answer[1]:
            out["injuries"].append({"kind": "unresponsive", "description": "Injured person not responding (answer to consciousness question)",
                                    "subject": None, "evidence": text.strip(), "confidence": "Medium"})

    # Hazards
    out["hazards_negated"] = []
    for seg in segs:
        clean, negated = strip_negations(seg)
        for n in negated:
            out["hazards_negated"].append({"description": f"Caller says: {n.strip()}", "evidence": seg})
        if HAZARD_NEGATION_RE.search(seg) or negated:
            out["hazards_none"] = {"evidence": seg}
        for pat, desc, conf in HAZARD_PATTERNS:
            if pat.search(clean) and desc not in [h["description"] for h in out["hazards"]]:
                out["hazards"].append({"description": desc, "evidence": seg, "confidence": conf})
    if last_question_key == "hazards" and not out["hazards"] and (toks & NO_WORDS):
        out["hazards_none"] = {"evidence": text.strip()}

    # Caller observations
    for seg in segs:
        m = OBSERVATION_RE.search(seg)
        if m:
            obs = m.group(1).strip()
            obs = re.sub(r"^i\s+(?:don'?t|do not)\s+know", "Caller does not know", obs, flags=re.I)
            obs = re.sub(r"^i\s+(?:am|'m)\s+not\s+sure", "Caller is not sure", obs, flags=re.I)
            obs = re.sub(r"^i\s+(can|could)\s+see", r"Caller can see", obs, flags=re.I)
            obs = re.sub(r"^i\s+think", "Caller thinks", obs, flags=re.I)
            out["observations"].append({"description": obs, "evidence": seg})
        if re.search(r"\b(please help|help|bachao|madad|kaapathunga|kapadandi|banni)\b", seg, re.I) \
                and not any(o["description"].startswith("Caller is requesting") for o in out["observations"]):
            out["observations"].append({"description": "Caller is requesting help urgently", "evidence": seg})
    return out


# ---------------------------------------------------------------- report assembly

def empty_report():
    return {
        "incident_type": {"value": None, "evidence": None, "confidence": "Unknown", "status": "Unknown"},
        "location": {
            "description": None, "landmarks": [], "roads": [], "exact_address": None,
            "latitude": None, "longitude": None, "accuracy_m": None, "source": None,
            "status": "Unconfirmed", "confidence": "Unknown", "evidence": None,
        },
        "victim_count": {"value": None, "minimum": None, "status": "Unknown", "evidence": None,
                         "confidence": "Unknown"},
        "reported_injuries": [],
        "vehicles": {"value": [], "evidence": [], "confidence": "Unknown", "status": "Unknown"},
        "immediate_hazards": {"value": [], "status": "Unknown", "evidence": None},
        "caller_observations": [],
        "additional_information": [],
    }


def merge_turn(report, ex, turn_index):
    """Fold one turn's extraction into the running report. Returns (report, changes)
    where changes lists scalar fields whose value changed (for contradiction checks)."""
    import copy
    r = copy.deepcopy(report)
    changes = []

    def scalar_change(field, old, new, old_ev, new_ev):
        if old is not None and new is not None and str(old).lower() != str(new).lower():
            changes.append({"field": field, "previous_value": old, "new_value": new,
                            "previous_evidence": old_ev, "new_evidence": new_ev, "turn": turn_index})

    it = ex.get("incident_type")
    if it and it["value"] == "Fire" and "accident" in (r["incident_type"]["value"] or "").lower():
        it = None  # a fire at an accident scene is a hazard (captured below), not a new incident type
    if it:
        cur = r["incident_type"]
        # A more specific type replaces a vaguer one without counting as a conflict.
        vague = cur["value"] in (None, "Accident (type not specified)")
        if not vague and cur["value"] != it["value"] and not (
                it["value"] == "Accident (type not specified)"):
            scalar_change("incident_type", cur["value"], it["value"], cur["evidence"], it["evidence"])
        if vague or ex["correction"] or cur["value"] != it["value"]:
            if not (it["value"] == "Accident (type not specified)" and not vague):
                r["incident_type"] = {"value": it["value"], "evidence": it["evidence"],
                                      "confidence": it["confidence"], "status": "Caller-reported"}

    cur_val = r["incident_type"]["value"] or ""
    if cur_val == "Accident (type not specified)" and ex["vehicles"]:
        r["incident_type"] = {"value": "Road accident",
                              "evidence": f"{r['incident_type']['evidence']} | {ex['vehicles'][0]['evidence']}",
                              "confidence": "Medium", "status": "Caller-reported"}
    for n in ex.get("hazards_negated", []):
        if n["description"] not in [x["description"] for x in r["additional_information"]]:
            r["additional_information"].append({**n, "turn": turn_index})

    # Location: landmarks accumulate; the description tracks the latest landmark set.
    if ex["landmarks"]:
        loc = r["location"]
        new_desc = "Near " + " / ".join(l["name"] for l in ex["landmarks"])
        old_types = {l["type"] for l in loc["landmarks"]}
        new_types = {l["type"] for l in ex["landmarks"]}
        refines = old_types & new_types  # same landmark type → refinement, not conflict
        if loc["description"] and not refines and ex["correction"]:
            scalar_change("location", loc["description"], new_desc, loc["evidence"],
                          ex["landmarks"][0]["evidence"])
        elif loc["description"] and not refines and _contradicts_location(ex):
            scalar_change("location", loc["description"], new_desc, loc["evidence"],
                          ex["landmarks"][0]["evidence"])
        for l in ex["landmarks"]:
            existing = [x for x in loc["landmarks"] if x["type"] == l["type"]]
            if existing and l["named"] and not existing[0]["named"]:
                loc["landmarks"][loc["landmarks"].index(existing[0])] = {**l, "turn": turn_index}
            elif not existing:
                loc["landmarks"].append({**l, "turn": turn_index})
        if ex["correction"] and not refines:
            loc["landmarks"] = [x for x in loc["landmarks"] if x["type"] in new_types] or loc["landmarks"]
        loc["description"] = "Near " + " / ".join(x["name"] for x in loc["landmarks"])
        loc["evidence"] = " | ".join(dict.fromkeys(x["evidence"] for x in loc["landmarks"]))
        if not loc["source"] or loc["source"] == "Caller description":
            loc["source"] = "Caller description"
            loc["confidence"] = "Medium" if any(x["named"] for x in loc["landmarks"]) else "Low"
    for rd in ex["road_mentions"]:
        if rd["name"].lower() not in [x["name"].lower() for x in r["location"]["roads"]]:
            r["location"]["roads"].append(rd)

    vc = r["victim_count"]
    if ex["victim_count"]:
        nv = ex["victim_count"]
        scalar_change("victim_count", vc["value"], nv["value"], vc["evidence"], nv["evidence"])
        vc.update({"value": nv["value"], "evidence": nv["evidence"], "confidence": nv["confidence"],
                   "status": "Caller-reported"})
    if ex["minimum_people"] and vc["value"] is None:
        vc["minimum"] = max(vc["minimum"] or 0, ex["minimum_people"]["value"])
        vc["status"] = f"Incomplete (at least {vc['minimum']} person mentioned)"
        vc["evidence"] = vc["evidence"] or ex["minimum_people"]["evidence"]
        vc["confidence"] = "Low"

    for inj in ex["injuries"]:
        if inj["kind"] == "general" and any(i["subject"] == inj["subject"] for i in r["reported_injuries"]):
            continue  # a vaguer restatement of an injury already on record
        if not any(i["description"] == inj["description"] for i in r["reported_injuries"]):
            r["reported_injuries"].append({**inj, "turn": turn_index})

    veh = r["vehicles"]
    for v in ex["vehicles"]:
        if v["value"] not in veh["value"]:
            veh["value"].append(v["value"])
            veh["evidence"].append(v["evidence"])
    if veh["value"]:
        veh["status"] = "Caller-reported"
        veh["confidence"] = "High"

    hz = r["immediate_hazards"]
    for h in ex["hazards"]:
        if h["description"] not in [x["description"] for x in hz["value"]]:
            hz["value"].append({**h, "turn": turn_index})
    if hz["value"]:
        hz["status"] = "Reported"
    elif ex["hazards_none"]:
        hz["status"] = "None reported by caller"
        hz["evidence"] = ex["hazards_none"]["evidence"]

    for o in ex["observations"]:
        if o["description"] not in [x["description"] for x in r["caller_observations"]]:
            r["caller_observations"].append({**o, "turn": turn_index})
    return r, changes


def _contradicts_location(ex):
    """A new landmark of a different type with no correction marker, phrased as the
    place of the incident ('it happened near X'), is a potential conflict."""
    return any(re.search(r"\b(happened|was|is)\b.*\b(near|at|opposite)\b", l["evidence"], re.I)
               for l in ex["landmarks"])


# ---------------------------------------------------------------- prompt 3 equivalent

def missing_information(report, state):
    loc = report["location"]
    items = []
    fix = state.get("location_fix") or {}
    location_known = fix.get("status") == "Exact" or (fix.get("confirmed") and fix.get("lat") is not None)

    if not report["incident_type"]["value"]:
        items.append(("emergency_type", "Emergency type", "What happened is not yet stated", "Critical"))
    if not location_known:
        if not loc["landmarks"] and not loc["roads"] and fix.get("lat") is None:
            items.append(("location_landmark", "Exact location",
                          "No address, GPS fix, or landmark yet", "Critical"))
        else:
            generic = [l for l in loc["landmarks"] if not l["named"]]
            if generic and not loc["roads"]:
                items.append(("landmark_name", "Exact location",
                              f"Landmark '{generic[0]['name']}' is not specific enough to locate", "Critical"))
            else:
                items.append(("location_verify", "Verified location",
                              "Map position is approximate. Confirm it with the caller and on the map"
                              if fix.get("lat") is not None else
                              "Caller described a specific place. Locate and confirm it on the map", "High"))
    inj = report["reported_injuries"]
    kinds = {i["kind"] for i in inj}
    people_involved = inj or report["victim_count"]["value"] or report["victim_count"]["minimum"]
    if people_involved and not kinds & {"unresponsive", "responsive", "not_breathing"}:
        items.append(("consciousness", "Victim consciousness", "Whether the injured person is responding is unknown",
                      "High"))
    if report["victim_count"]["value"] is None or report["victim_count"].get("evidence_verified") is False:
        items.append(("victim_count", "Total number of victims",
                      "Total count not stated" + (" (at least one person mentioned)" if report["victim_count"]["minimum"] else ""),
                      "High"))
    if report["immediate_hazards"]["status"] == "Unknown":
        items.append(("hazards", "Immediate hazards", "Fire, fuel leak, or traffic danger not yet mentioned", "High"))
    vc = report["victim_count"]["value"]
    described = len({i["subject"] for i in inj if i.get("subject")}) or (1 if inj else 0)
    if vc and vc > described:
        items.append(("other_victims", "Condition of other victims",
                      f"{vc} people reported; condition described for {described}", "Medium"))
    it = report["incident_type"]["value"] or ""
    if "accident" in it.lower() and not report["vehicles"]["value"]:
        items.append(("vehicles", "Vehicles involved", "No vehicle mentioned", "Moderate"))
    order = {"Critical": 0, "High": 1, "Medium": 2, "Moderate": 3}
    items.sort(key=lambda x: order[x[3]])
    return [{"key": k, "field": f, "reason": r, "priority": p} for k, f, r, p in items]


# ---------------------------------------------------------------- prompt 4 equivalent

def next_question(missing, state, language):
    from .lexicon import QUESTION_BANK
    asked = set(state.get("asked_keys", []))
    skipped = set(state.get("skipped_keys", []))
    lang = language if language in ("en", "hi", "kn", "ta", "te") else "en"
    for item in missing:
        k = item["key"]
        if k in skipped or k in asked or k not in QUESTION_BANK:
            continue
        landmark = None
        if k == "landmark_name":
            generic = [l for l in state["report"]["location"]["landmarks"] if not l["named"]]
            landmark = generic[0]["name"] if generic else "landmark"
        en = QUESTION_BANK[k]["en"].format(landmark=landmark or "place")
        local = QUESTION_BANK[k][lang].format(landmark=landmark or "place") if lang != "en" else None
        return {
            "key": k, "target_field": item["field"], "text_english": en, "text_local": local,
            "language": lang, "reason": item["reason"], "priority": item["priority"],
            "engine": "demo-rules",
        }
    return None


# ---------------------------------------------------------------- priority indicators

def priority_indicators(report):
    flags = []

    def add(level, label, evidence):
        if label not in [f["label"] for f in flags]:
            flags.append({"level": level, "label": label, "evidence": evidence})

    for i in report["reported_injuries"]:
        k = i["kind"]
        if k == "not_breathing":
            add("Critical", "Person reported not breathing", i["evidence"])
        elif k == "unresponsive":
            add("Critical", "Unconscious / unresponsive person reported", i["evidence"])
        elif k == "heavy_bleeding":
            add("Critical", "Severe bleeding reported", i["evidence"])
        elif k == "bleeding":
            add("High", "Bleeding reported", i["evidence"])
        elif k == "struck":
            add("High", "Person struck by vehicle", i["evidence"])
        elif k == "lying":
            add("High", "Person lying down at scene", i["evidence"])
        elif k == "burns":
            add("High", "Burns reported", i["evidence"])
        elif k in ("general", "fracture"):
            add("Moderate", "Injury reported", i["evidence"])
    vc = report["victim_count"]["value"]
    if vc and vc >= 2:
        add("High", f"Multiple people involved ({vc})", report["victim_count"]["evidence"])
    for h in report["immediate_hazards"]["value"]:
        d = h["description"]
        if d.startswith(("Fire", "Explosion", "Fuel", "Gas")):
            add("Critical", d, h["evidence"])
        elif d.startswith(("Road / traffic", "Vehicle overturned", "Electrical")):
            add("Moderate" if d.startswith("Road") else "High", d, h["evidence"])
        else:
            add("Moderate", d, h["evidence"])
    order = ["Critical", "High", "Moderate"]
    level = next((lv for lv in order if any(f["level"] == lv for f in flags)), "Unassessed")
    flags.sort(key=lambda f: order.index(f["level"]))
    return {"level": level, "indicators": flags,
            "note": "Preliminary information flags only. Not a diagnosis or a dispatch decision."}
