"""Run with:  python -m unittest discover -s tests -v"""
import io
import os
import tempfile
import unittest
from unittest import mock

os.environ["DATABASE_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["RESQAI_DEMO_MODE"] = "1"  # tests never call the real Gemini API

import app as resq  # noqa: E402
from backend import config, pipeline, rules  # noqa: E402


def run(texts, ask=False):
    st = pipeline.new_state("T-1")
    for t in texts:
        st = pipeline.process_statement(st, t)
        if ask and st["next_question"]:
            st = pipeline.mark_question(st, "asked")
    return st


class DemoScenarios(unittest.TestCase):
    def test_1_code_mixed(self):
        st = run(["Sir accident agide near the petrol bunk. One person is bleeding. Bike and car collided."])
        u = st["turns"][0]["understanding"]
        self.assertEqual(u["detected_languages"][:2], ["Kannada", "English"])
        r = st["report"]
        self.assertEqual(r["incident_type"]["value"], "Road accident")
        self.assertEqual(r["vehicles"]["value"], ["Bike", "Car"])
        self.assertTrue(any(i["kind"] == "bleeding" for i in r["reported_injuries"]))
        self.assertIsNone(r["victim_count"]["value"])  # total never stated
        self.assertEqual(st["next_question"]["key"], "landmark_name")
        self.assertIn("petrol bunk", st["next_question"]["text_english"])
        self.assertIsNotNone(st["next_question"]["text_local"])  # Kannada version

    def test_2_out_of_order(self):
        st = run(["Three people... near railway crossing... one is unconscious... it was a car accident."])
        r = st["report"]
        self.assertEqual(r["victim_count"]["value"], 3)
        self.assertIn("railway crossing", r["location"]["description"])
        self.assertTrue(any(i["kind"] == "unresponsive" for i in r["reported_injuries"]))
        keys = [m["key"] for m in st["missing"]]
        self.assertIn("landmark_name", keys)
        self.assertIn("other_victims", keys)
        self.assertEqual(st["priority"]["level"], "Critical")

    def test_3_unknown_address(self):
        st = run(["An accident happened near a big temple. I don't know the area name."])
        loc = st["report"]["location"]
        self.assertIsNone(loc["exact_address"])
        self.assertEqual(loc["status"], "Unconfirmed")
        self.assertEqual(loc["landmarks"][0]["type"], "temple")
        self.assertEqual(st["next_question"]["key"], "landmark_name")
        self.assertNotEqual(st["report"]["incident_type"]["value"], "Road accident")  # not assumed

    def test_4_contradiction(self):
        st = run(["There are two people injured.", "Sorry, there are actually three injured."])
        self.assertEqual(st["report"]["victim_count"]["value"], 3)
        c = st["contradictions"][0]
        self.assertEqual((c["field"], c["previous_value"], c["new_value"], c["type"]),
                         ("victim_count", 2, 3, "Correction"))
        self.assertEqual(st["field_history"]["victim_count"][0]["value"], 2)

    def test_5_panicked(self):
        st = run(["Please help! Truck hit someone! He's lying on the road! I don't know what happened!"])
        r = st["report"]
        self.assertIn("Truck", r["vehicles"]["value"])
        self.assertEqual(r["victim_count"]["minimum"], 1)
        self.assertIsNone(r["victim_count"]["value"])
        self.assertLess(len(st["next_question"]["text_english"]), 100)

    def test_6_incomplete(self):
        st = run(["Accident near the highway. One person is hurt."])
        r = st["report"]
        self.assertEqual(r["incident_type"]["value"], "Road accident")
        self.assertIn("highway", r["location"]["description"].lower())
        keys = [m["key"] for m in st["missing"]]
        self.assertIn("victim_count", keys)
        self.assertIn("consciousness", keys)

    def test_unmarked_location_conflict_is_flagged_not_resolved(self):
        st = run(["Accident on the road near the railway station.", "It happened near the bus stop."])
        c = st["contradictions"][0]
        self.assertEqual(c["type"], "Conflict")
        self.assertEqual(c["status"], "Unresolved")
        self.assertEqual(st["report"]["location"]["confidence"], "Low")

    def test_no_repeated_questions_and_yes_no_answers(self):
        st = pipeline.new_state("T-2")
        st = pipeline.process_statement(st, "Accident near Indian Oil petrol bunk on MG Road. One person is bleeding.")
        asked = []
        for answer in ["No, he is not responding.", "Only one person is hurt.", "no"]:
            asked.append(st["next_question"]["key"])
            st = pipeline.mark_question(st, "asked")
            st = pipeline.process_statement(st, answer)
        self.assertEqual(len(asked), len(set(asked)))
        kinds = {i["kind"] for i in st["report"]["reported_injuries"]}
        self.assertIn("unresponsive", kinds)
        self.assertEqual(st["report"]["immediate_hazards"]["status"], "None reported by caller")

    def test_negated_fire_is_not_a_fire(self):
        st = run(["Accident hua hai near the bus stop.", "no fire, but the bus is blocking the road"])
        r = st["report"]
        self.assertEqual(r["incident_type"]["value"], "Road accident")
        hz = [h["description"] for h in r["immediate_hazards"]["value"]]
        self.assertIn("Road / traffic blocked", hz)
        self.assertNotIn("Fire reported", hz)

    def test_native_script_not_invented(self):
        u = rules.understand("ಅಪಘಾತ ಆಗಿದೆ")
        self.assertIn("Kannada", u["detected_languages"])
        self.assertTrue(u["english_interpretation"].startswith("[Demo"))


class OperatorActions(unittest.TestCase):
    def test_edit_confirm_unknown_and_location(self):
        st = run(["Accident near the highway. One person is hurt."])
        st = pipeline.operator_field(st, "victim_count", "edit", "2")
        self.assertEqual(st["report"]["victim_count"]["value"], 2)
        self.assertEqual(st["report"]["victim_count"]["status"], "Operator-edited")
        st = pipeline.process_statement(st, "The car is on fire.")
        self.assertEqual(st["report"]["victim_count"]["value"], 2)  # operator value survives
        st = pipeline.operator_field(st, "vehicles", "unknown")
        self.assertNotIn("vehicles", [m["key"] for m in st["missing"]])
        st = pipeline.set_location(st, {"source": "Landmark candidate", "lat": 12.9, "lon": 77.6,
                                        "address": "Somewhere"})
        self.assertEqual(st["report"]["location"]["status"], "Approximate")
        self.assertIsNone(st["report"]["location"]["exact_address"])  # candidate is not verified
        st = pipeline.set_location(st, {"source": "GPS", "lat": 12.9, "lon": 77.6, "accuracy_m": 12})
        self.assertEqual(st["report"]["location"]["status"], "Exact")
        self.assertNotIn("landmark_name", [m["key"] for m in st["missing"]])
        rep = pipeline.build_final_report(st)
        self.assertTrue(rep["summary"])
        self.assertIn("Fire reported", " ".join(rep["indicators"]))

    def test_resolve_contradiction(self):
        st = run(["Accident on the road near the railway station.", "It happened near the bus stop."])
        st = pipeline.resolve_contradiction(st, 0, "previous")
        self.assertEqual(st["report"]["location"]["description"], "Near railway station")
        self.assertEqual(st["contradictions"][0]["status"], "Resolved by operator")


class Api(unittest.TestCase):
    def setUp(self):
        self.c = resq.app.test_client()

    def test_full_flow(self):
        self.assertEqual(self.c.get("/api/status").json["mode"], "demo")
        inc = self.c.post("/api/incidents", json={}).json
        iid = inc["id"]
        r = self.c.post(f"/api/incidents/{iid}/statements", json={"text": ""})
        self.assertEqual(r.status_code, 400)
        r = self.c.post(f"/api/incidents/{iid}/statements",
                        json={"text": "Three people... near railway crossing... one is unconscious... it was a car accident."})
        self.assertEqual(r.status_code, 200)
        j = r.json["summary_json"]
        self.assertTrue(j["operator_verification_required"])
        key = r.json["next_question"]["key"]
        r = self.c.post(f"/api/incidents/{iid}/question", json={"action": "skip", "key": key})
        self.assertNotEqual((r.json["next_question"] or {}).get("key"), key)
        r = self.c.post(f"/api/incidents/{iid}/location", json={"source": "GPS", "lat": 999, "lon": 0})
        self.assertEqual(r.status_code, 400)
        r = self.c.post(f"/api/incidents/{iid}/fields/incident_type", json={"action": "confirm"})
        self.assertEqual(r.json["report"]["incident_type"]["status"], "Operator-confirmed")
        r = self.c.post(f"/api/incidents/{iid}/report")
        self.assertEqual(r.status_code, 200)
        self.c.post(f"/api/incidents/{iid}/close")
        r = self.c.post(f"/api/incidents/{iid}/statements", json={"text": "hello"})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(any(x["id"] == iid for x in self.c.get("/api/incidents").json))
        self.assertGreater(len(self.c.get(f"/api/incidents/{iid}/audit").json), 3)

    def test_all_scenarios_run(self):
        for s in self.c.get("/api/scenarios").json:
            r = self.c.post(f"/api/scenarios/{s['id']}/run")
            self.assertEqual(r.status_code, 200, s["id"])
        self.assertEqual(self.c.post("/api/scenarios/nope/run").status_code, 404)

    def test_transcribe_without_engine(self):
        with mock.patch("backend.transcription.available_engine", return_value=None):
            r = self.c.post("/api/transcribe", data={"audio": (io.BytesIO(b"x"), "a.webm")},
                            content_type="multipart/form-data")
        self.assertEqual(r.status_code, 503)


class MockedGemini(unittest.TestCase):
    """Exercises the Gemini code path with canned responses (no network)."""

    def fake(self, system, user):
        if system.startswith("You are a multilingual"):
            return {"detected_languages": ["Kannada", "English"], "primary_language_code": "kn",
                    "code_mixed": True, "english_interpretation": "Sir, an accident has happened near the petrol bunk.",
                    "unclear_phrases": [], "glossed_terms": [{"term": "agide", "meaning": "has happened"}]}
        if system.startswith("You are an emergency information extraction"):
            return {
                "incident_type": {"value": "Road accident", "evidence": "accident agide near the petrol bunk", "confidence": "High"},
                "location": {"description": "Near the petrol bunk", "evidence": "near the petrol bunk", "confidence": "Low",
                             "landmarks": [{"name": "petrol bunk", "type": "petrol bunk", "named": False, "evidence": "near the petrol bunk"}],
                             "roads": []},
                # hallucinated: caller never said four
                "victim_count": {"value": 4, "evidence": "four people are injured", "confidence": "High"},
                "reported_injuries": [{"kind": "bleeding", "description": "One person bleeding", "subject": "One person",
                                       "evidence": "One person is bleeding", "confidence": "High"}],
                "vehicles": [{"value": "Bike", "evidence": "Bike and car collided"}],
                "immediate_hazards": {"status": "Unknown", "value": [], "evidence": None},
                "caller_observations": [], "additional_information": [],
            }
        if system.startswith("You are an emergency information completeness"):
            return {"missing_information": [{"key": "victim_count", "field": "Victims", "reason": "x", "priority": "High"},
                                            {"key": "landmark_name", "field": "Exact location", "reason": "generic", "priority": "Critical"}]}
        if system.startswith("You are an intelligent emergency call questioning"):
            raise pipeline.GeminiError("simulated timeout")
        return {"contradictions": []}

    def test_guards_and_fallback(self):
        with mock.patch.object(config, "gemini_enabled", return_value=True), \
                mock.patch.object(pipeline, "generate_json", side_effect=self.fake):
            st = pipeline.new_state("G-1")
            st = pipeline.process_statement(st, "Sir accident agide near the petrol bunk. One person is bleeding. Bike and car collided.")
        vc = st["report"]["victim_count"]
        self.assertEqual(vc["confidence"], "Low")  # hallucinated evidence downgraded
        self.assertIn("Victim count", st["report"]["evidence_flags"])
        # the unverified count does not count as answered, so it stays missing
        self.assertIn("victim_count", [m["key"] for m in st["missing"]])
        # the question stage failed and fell back to rules
        self.assertEqual(st["next_question"]["engine"], "demo-rules")
        self.assertTrue(any(p["engine"] == "demo-rules (fallback)" and "timeout" in (p["error"] or "")
                            for p in st["pipeline_log"]))
        self.assertEqual(st["turns"][0]["understanding"]["engine"], "gemini")


if __name__ == "__main__":
    unittest.main()


def make_photo(lat=None, lon=None, taken=None, accuracy=None):
    """Build an in-memory JPEG, optionally with an EXIF GPS geotag."""
    from datetime import datetime, timezone
    from PIL import Image
    img = Image.new("RGB", (64, 48), (40, 80, 160))
    exif = Image.Exif()
    exif[271], exif[272] = "TestCam", "Model 1"
    if lat is not None:
        def dms(v):
            v = abs(v); d = int(v); m = int((v - d) * 60); s = round(((v - d) * 60 - m) * 60, 4)
            return (float(d), float(m), float(s))
        gps = exif.get_ifd(0x8825)
        gps[1] = "N" if lat >= 0 else "S"; gps[2] = dms(lat)
        gps[3] = "E" if lon >= 0 else "W"; gps[4] = dms(lon)
        if accuracy is not None:
            gps[31] = float(accuracy)
        t = taken or datetime.now(timezone.utc)
        gps[29] = t.strftime("%Y:%m:%d")
        gps[7] = (float(t.hour), float(t.minute), float(t.second))
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    buf.seek(0)
    return buf


class PhotoGeotag(unittest.TestCase):
    def setUp(self):
        self.c = resq.app.test_client()
        self.iid = self.c.post("/api/incidents", json={}).json["id"]
        self.geo = mock.patch("backend.geocode.reverse", return_value={"address": "Hosur Road, Bengaluru"})
        self.geo.start()

    def tearDown(self):
        self.geo.stop()

    def upload(self, buf, name="scene.jpg"):
        return self.c.post(f"/api/incidents/{self.iid}/photo-location",
                           data={"photo": (buf, name)}, content_type="multipart/form-data")

    def test_recent_geotag_sets_location(self):
        r = self.upload(make_photo(12.9172, 77.6229, accuracy=8))
        self.assertEqual(r.status_code, 200, r.json)
        p = r.json["photo"]
        self.assertAlmostEqual(p["lat"], 12.9172, places=4)
        self.assertAlmostEqual(p["lon"], 77.6229, places=4)
        self.assertEqual(p["device"], "TestCam Model 1")
        self.assertLessEqual(p["age_minutes"], 2)
        loc = r.json["incident"]["report"]["location"]
        self.assertEqual(loc["source"], "Photo geotag")
        self.assertEqual(loc["status"], "Approximate")  # never auto-verified
        self.assertIsNone(loc["exact_address"])
        rep = self.c.post(f"/api/incidents/{self.iid}/report").json
        self.assertTrue(any(f["label"] == "Photo geotag" for f in rep["facts"]))

    def test_old_photo_is_flagged(self):
        from datetime import datetime, timedelta, timezone
        r = self.upload(make_photo(12.9, 77.6, taken=datetime.now(timezone.utc) - timedelta(days=3)))
        self.assertEqual(r.status_code, 200)
        self.assertIn("may not show where the caller is now", r.json["incident"]["location_fix"]["label"])

    def test_southern_western_hemisphere(self):
        r = self.upload(make_photo(-33.8688, -70.6483))
        self.assertLess(r.json["photo"]["lat"], 0)
        self.assertLess(r.json["photo"]["lon"], 0)

    def test_photo_without_geotag(self):
        with mock.patch("backend.photo_geo._tesseract_cmd", return_value=None):
            r = self.upload(make_photo())
        self.assertEqual(r.status_code, 422)
        self.assertIn("No location found", r.json["error"])
        self.assertIn("camera location was off", r.json["error"])
        self.assertIsNone(self.c.get(f"/api/incidents/{self.iid}").json["location_fix"])

    def test_not_an_image(self):
        r = self.upload(io.BytesIO(b"not really a jpeg"), "x.jpg")
        self.assertEqual(r.status_code, 422)

    def test_missing_file(self):
        r = self.c.post(f"/api/incidents/{self.iid}/photo-location", data={}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 400)


def make_stamped_photo(stamp="Lat 12.971599° Long 77.594566°"):
    """Scene with a GPS Map Camera-style stamp and NO metadata (like a forwarded photo)."""
    import glob
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1600, 1200), (110, 130, 120))
    fonts = glob.glob("/usr/share/fonts/**/DejaVuSans.ttf", recursive=True) + \
        glob.glob("C:/Windows/Fonts/arial.ttf")
    font = ImageFont.truetype(fonts[0], 34) if fonts else ImageFont.load_default()
    d = ImageDraw.Draw(img)
    d.rectangle([360, 880, 1580, 1180], fill=(20, 20, 20))
    d.text((390, 910), "Bengaluru, Karnataka, India", font=font, fill="white")
    d.text((390, 1000), stamp, font=font, fill="white")
    d.text((390, 1080), "23/11/26 10:42 AM GMT +05:30", font=font, fill="white")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=75)
    buf.seek(0)
    return buf


class PhotoFallbacks(unittest.TestCase):
    def setUp(self):
        self.c = resq.app.test_client()
        self.iid = self.c.post("/api/incidents", json={}).json["id"]
        self.geo = mock.patch("backend.geocode.reverse", return_value={"address": "MG Road"})
        self.geo.start()

    def tearDown(self):
        self.geo.stop()

    def upload(self, buf, name="stamp.jpg"):
        return self.c.post(f"/api/incidents/{self.iid}/photo-location",
                           data={"photo": (buf, name)}, content_type="multipart/form-data")

    @unittest.skipUnless(__import__("backend.photo_geo", fromlist=["x"]).ocr_available(), "Tesseract not installed")
    def test_printed_stamp_read_by_ocr(self):
        r = self.upload(make_stamped_photo())
        self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(r.json["photo"]["method"], "stamp-ocr")
        self.assertAlmostEqual(r.json["photo"]["lat"], 12.971599, places=5)
        self.assertAlmostEqual(r.json["photo"]["lon"], 77.594566, places=5)
        self.assertEqual(r.json["incident"]["report"]["location"]["status"], "Approximate")

    def test_printed_stamp_read_by_gemini_when_no_ocr(self):
        fake = {"coordinates_text": "Lat 12.971599° Long 77.594566°", "address_text": "Bengaluru",
                "datetime_text": "23/11/26 10:42 AM"}
        with mock.patch("backend.photo_geo._tesseract_cmd", return_value=None), \
                mock.patch.object(config, "gemini_enabled", return_value=True), \
                mock.patch("backend.gemini_client.generate_json_with_image", return_value=fake):
            r = self.upload(make_stamped_photo())
        self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(r.json["photo"]["method"], "stamp-gemini")
        self.assertEqual(r.json["photo"]["stamp_address"], "Bengaluru")

    def test_gemini_cannot_invent_coordinates(self):
        fake = {"coordinates_text": None, "address_text": None, "datetime_text": None}
        with mock.patch("backend.photo_geo._tesseract_cmd", return_value=None), \
                mock.patch.object(config, "gemini_enabled", return_value=True), \
                mock.patch("backend.gemini_client.generate_json_with_image", return_value=fake):
            r = self.upload(make_stamped_photo(stamp="No coordinates here"))
        self.assertEqual(r.status_code, 422)
        self.assertIn("no camera data at all", r.json["error"])

    def test_xmp_geotag(self):
        from PIL import Image
        img = Image.new("RGB", (40, 30))
        buf = io.BytesIO()
        img.save(buf, "JPEG")
        xmp = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description '
               b'exif:GPSLatitude="12,58.296N" exif:GPSLongitude="77,35.674E"/></rdf:RDF></x:xmpmeta>')
        data = buf.getvalue()
        data = data[:2] + b"\xff\xe1" + (len(xmp) + 31).to_bytes(2, "big") + b"http://ns.adobe.com/xap/1.0/\x00" + xmp + data[2:]
        r = self.upload(io.BytesIO(data), "x.jpg")
        self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(r.json["photo"]["method"], "xmp")
        self.assertAlmostEqual(r.json["photo"]["lat"], 12.9716, places=3)

    def test_typed_coordinates(self):
        for text in ["12.971599, 77.594566", "Lat 12.971599° Long 77.594566°", "12°58'17.8\"N 77°35'40.4\"E"]:
            r = self.c.post(f"/api/incidents/{self.iid}/coordinates", json={"text": text})
            self.assertEqual(r.status_code, 200, text)
            self.assertAlmostEqual(r.json["lat"], 12.9716, places=3)
            self.assertEqual(r.json["incident"]["report"]["location"]["source"], "Typed coordinates")
        r = self.c.post(f"/api/incidents/{self.iid}/coordinates", json={"text": "near the temple"})
        self.assertEqual(r.status_code, 400)


class CoordinateParser(unittest.TestCase):
    def test_formats(self):
        from backend.coords import parse_coordinates as p
        cases = {
            "Lat 12.971599° Long 77.594566°": (12.971599, 77.594566),
            "Latitude: 12.9716 Longitude: 77.5946": (12.9716, 77.5946),
            "12.9716,77.5946": (12.9716, 77.5946),
            "12.9716 N 77.5946 E": (12.9716, 77.5946),
            "N 12° 58.297' E 77° 35.673'": (12.97162, 77.59455),
            "Lat -33.8688° Long -70.6483°": (-33.8688, -70.6483),
            "Lat 12,971599° Long 77,594566°": (12.971599, 77.594566),
        }
        for text, (lat, lon) in cases.items():
            got = p(text)
            self.assertIsNotNone(got, text)
            self.assertAlmostEqual(got[0], lat, places=4, msg=text)
            self.assertAlmostEqual(got[1], lon, places=4, msg=text)
        for junk in ["Call 9876543210 at 10.30", "Plot 12, 3rd cross, 560034", "0.000, 0.000"]:
            self.assertIsNone(p(junk), junk)
