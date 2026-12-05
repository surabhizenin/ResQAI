# ResQAI – AI-Powered Multilingual Emergency Communication Assistant

A working prototype that helps emergency operators turn chaotic, out-of-order, multilingual
caller statements into evidence-backed incident reports. **It assists operators; it never
replaces them.**

> **Simulation only.** ResQAI is not connected to any emergency service and places no calls.

---

## 1. Quick start (VS Code)

1. Unzip and open the `ResQAI` folder in VS Code (**File → Open Folder…**).
2. Open a terminal (**Terminal → New Terminal**) and run:

   **Windows**
   ```bat
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   copy .env.example .env
   python app.py
   ```

   **macOS / Linux**
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   python app.py
   ```

3. Open **http://127.0.0.1:5000** in your browser.

Shortcut: double-click `run.bat` (Windows) or run `./run.sh` (macOS/Linux), which does all of
the above.

In VS Code you can also press **F5** and pick **Run ResQAI**. If VS Code asks for an interpreter,
choose the one inside `venv`. (On Windows, set *Python: Select Interpreter* →
`venv\Scripts\python.exe`.)

Requires **Python 3.10+**. Internet access is needed for the map tiles, fonts, geocoding and
Gemini; everything else runs locally.

---

## 2. Modes

| Mode | When | What happens |
|---|---|---|
| **Demonstration** | No `GEMINI_API_KEY` in `.env` (default) | A deterministic rule-based engine runs every stage. All six test scenarios work. |
| **Live AI** | `GEMINI_API_KEY` set | Each pipeline stage calls Gemini. If a call fails, that stage falls back to the rule engine and the UI shows it. |

### Configure Gemini
1. Create a key at https://aistudio.google.com/app/apikey
2. In `.env`: `GEMINI_API_KEY=your-key-here`
3. Restart `python app.py`. The header pill changes from *Demonstration mode* to *Live AI*.

Set `RESQAI_DEMO_MODE=1` to force demonstration mode even with a key.

### Configure speech recognition (optional)
`faster-whisper` is in `requirements.txt`. The first transcription downloads the Whisper model
(about 460 MB for `small`). Change size with `WHISPER_MODEL_SIZE` (`tiny`, `base`, `small`,
`medium`, `large-v3`). Larger models recognise Kannada, Tamil and Telugu noticeably better but
are slower on CPU. If it is not installed, voice input shows a clear message and text input
still works.

To skip it, remove the `faster-whisper` line from `requirements.txt` before installing.

---

## 3. Using the app

1. **Home**: start a new incident, replay a demonstration call, or reopen a previous one.
2. **Caller input**: type, record (microphone), or upload audio. Whisper transcripts land in the
   text box for you to check before analysis. Press **Analyse statement** (or Ctrl+Enter).
3. **AI analysis**: language detection and English meaning, extracted fields with the caller's
   own words as evidence, missing information, contradiction alerts, and the next suggested
   question. Click **I asked this** to add it to the transcript, then type the caller's answer.
4. **Location**: GPS (browser permission), **photo geotag**, landmark search on OpenStreetMap,
   map pin, or typed text. A landmark match is shown as a *candidate*, never as a verified caller location.
   Without any method the status stays **UNCONFIRMED**.
5. **Operator dashboard**: confirm, edit, or mark unknown for each field. Operator values always
   override the AI. **Generate final report** produces a report you can print or download as JSON.

### Photo geotag
On the Location screen, **Photo with location** finds the location in a caller's photo. It tries,
in order:

1. **Hidden EXIF GPS tag** saved by the phone camera (coordinates, accuracy, time, camera model).
2. **Hidden XMP GPS tag** (used by some apps and drones instead of EXIF).
3. **Printed stamp** from geotag camera apps such as *GPS Map Camera*: the text box at the bottom
   with address and "Lat 12.97° Long 77.59°". Read offline with **Tesseract OCR** if installed,
   otherwise by **Gemini** if a key is configured.
4. If none of these work, type the coordinates printed on the photo into
   **Coordinates printed on the photo**. Accepts `12.971599, 77.594566`,
   `Lat 12.971599° Long 77.594566°`, or `12°58'17.8"N 77°35'40.4"E`.

When nothing is found, the message says why (no camera data at all means the photo was re-saved or
sent through an app; camera data without location means camera location was off).

- The photo is **not stored**. Only its location data is kept; the preview stays in your browser.
- The result is always **Approximate**: a photo shows where it was *taken*, not necessarily where
  the caller is now. Old photos get a warning. Stamp readings say to compare the numbers with the photo.
- WhatsApp and most chat apps remove the hidden tag, but a printed stamp survives, which is why
  step 3 exists.
- iPhone HEIC photos need `pillow-heif` (in `requirements.txt`).

#### Install Tesseract (optional, recommended, reads printed stamps offline)
- **Windows:** install from https://github.com/UB-Mannheim/tesseract/wiki (default folder is
  detected automatically). If you installed elsewhere, set `TESSERACT_CMD` in `.env` to the full
  path of `tesseract.exe`.
- **macOS:** `brew install tesseract`
- **Ubuntu/Debian:** `sudo apt install tesseract-ocr`

Restart `python app.py`; **System status → Photo stamps** shows *Tesseract OCR* when it is found.

---

## 4. Demonstration scenarios

| # | Scenario | Checks |
|---|---|---|
| 1 | Code-mixed Kannada + English | Language detection, road accident, bike + car, bleeding, asks for petrol bunk name |
| 2 | Out-of-order | Victim count 3, railway crossing, unconscious person, missing crossing name and other victims |
| 3 | Unknown address | Address stays Unknown, temple landmark, asks for name or road, nothing invented |
| 4 | Contradiction | 2 → 3 injured detected as a correction, history kept |
| 5 | Panicked caller | Truck, one person on the road, short question |
| 6 | Incomplete | Road accident near highway, incomplete counts, follow-up question |
| 7 | Location correction | Railway station → bus station flagged |
| 8 | Full adaptive call | Questions change with each answer; none repeated |

---

## 5. Architecture

```
ResQAI/
├── app.py                   Flask app + REST API
├── backend/
│   ├── config.py            Environment configuration (.env)
│   ├── prompts.py           Six modular system prompts
│   ├── pipeline.py          Orchestration, safety guards, operator actions, final report
│   ├── gemini_client.py     Gemini REST client (JSON mode)
│   ├── rules.py             Rule-based demo engine / fallback
│   ├── lexicon.py           Language markers, glossary, 5-language question bank
│   ├── transcription.py     faster-whisper / openai-whisper wrapper
│   ├── geocode.py           OpenStreetMap Nominatim proxy
│   ├── photo_geo.py         Photo location: EXIF, XMP, printed stamp (OCR / Gemini)
│   ├── coords.py            Parses coordinates from stamp text or typed input
│   ├── scenarios.py         Demonstration calls
│   └── db.py                SQLite: incidents, turns, audit log
├── templates/index.html     Single-page UI (5 screens)
├── static/css/style.css
├── static/js/app.js
├── tests/test_resqai.py     Unit + API tests (includes mocked Gemini)
├── data/                    SQLite database is created here
├── .vscode/                 Launch configs (F5) and settings
├── .env.example  requirements.txt  run.bat  run.sh
```

### Pipeline per caller statement
1. **Multilingual understanding**: languages, faithful English meaning, unclear phrases
2. **Structured extraction**: all fields from the whole conversation, each with evidence
3. **Missing information**: prioritised gaps
4. **Adaptive question**: one short question in the caller's language
5. **Contradiction detection**: corrections vs unresolved conflicts
6. **Final report** (on request): facts vs AI suggestions, clearly separated

### Safety guards (regardless of engine)
- Evidence verification: an AI value whose evidence is not in the caller's words is flagged,
  set to Low confidence, and still treated as missing.
- Conflicts are never silently overwritten; earlier values are kept in history.
- Already-answered, asked, or skipped questions are never suggested again.
- Priority indicators are preliminary flags, not diagnoses or dispatch decisions.
- GPS is only requested after browser permission.

---

## 6. API summary

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/status` | Mode, speech engine, DB health |
| GET/POST | `/api/incidents` | List / create |
| GET | `/api/incidents/<id>` | Full incident state |
| POST | `/api/incidents/<id>/statements` | Analyse a caller statement |
| POST | `/api/incidents/<id>/question` | `{action: asked|skip}` |
| POST | `/api/incidents/<id>/fields/<field>` | `{action: confirm|edit|unknown, value}` |
| POST | `/api/incidents/<id>/contradictions/<n>/resolve` | `{choice: previous|new}` |
| POST | `/api/incidents/<id>/location` | Set / confirm / clear location |
| POST | `/api/incidents/<id>/photo-location` | Find location in a photo (multipart `photo`) |
| POST | `/api/incidents/<id>/coordinates` | Use typed coordinates `{text}` |
| POST | `/api/incidents/<id>/report` | Generate final report |
| POST | `/api/scenarios/<id>/run` | Play a demonstration call |
| POST | `/api/transcribe` | Audio → text (multipart `audio`) |
| GET | `/api/geocode/reverse`, `/api/geocode/search` | OpenStreetMap lookups |

---

## 7. Tests

```bash
python -m unittest discover -s tests -v
```
Or press F5 → **Run tests**, or use the VS Code Testing panel. Tests force demonstration mode
and never call the real Gemini API.

---

## 8. Troubleshooting

| Problem | Fix |
|---|---|
| `python` not found (Windows) | Install Python from python.org and tick *Add to PATH* |
| Script execution blocked when activating venv (PowerShell) | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or use Command Prompt |
| Map is blank | Check internet access; map tiles come from OpenStreetMap |
| "Speech recognition is not installed" | `pip install faster-whisper` |
| Microphone blocked | Allow mic access in the browser; it only works on `localhost` or HTTPS |
| Gemini errors shown in the Pipeline panel | Check the key, model name and quota; the app keeps working on the rule engine |
| Port 5000 in use | Set `PORT=5050` in `.env` |
| "No location found in this photo" | Read the reason in the message. For geotag-app photos install Tesseract or add a Gemini key, or type the printed coordinates |
| On a phone, the photo loses its location when picked | Pick the file through "Files"/"Browse" rather than the gallery; Android's gallery picker removes location |
| HEIC photo not readable | `pip install pillow-heif` |

---

## 9. Limitations

- The demo engine's regional-language coverage is a small glossary for the test scenarios; full
  understanding requires Gemini.
- Question translations in Kannada, Hindi, Tamil and Telugu should be reviewed by native speakers.
- Confidence levels are qualitative model judgements, not validated accuracy.
- Prototype only: no authentication, encryption at rest, or production hardening.
