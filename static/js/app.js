/* ResQAI operator console. Vanilla JS, no build step. */
(() => {
  "use strict";

  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const app = {
    incident: null,
    status: null,
    scenarios: [],
    lastReport: null,
    animating: false,
    map: null,
    layers: {},
    pendingPin: null,
  };

  // ------------------------------------------------------------- API
  async function api(method, path, body, isForm = false) {
    const opts = { method, headers: {} };
    if (body !== undefined) {
      if (isForm) opts.body = body;
      else { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    }
    let res;
    try { res = await fetch(path, opts); }
    catch { throw new Error("Cannot reach the ResQAI server. Check that app.py is running."); }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status}).`);
    return data;
  }

  function toast(msg, isError = false) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.toggle("error", isError);
    t.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove("show"), isError ? 5200 : 2600);
  }

  async function busy(btn, fn) {
    const label = btn?.textContent;
    if (btn) { btn.disabled = true; btn.textContent = "Working…"; }
    try { return await fn(); }
    catch (e) { toast(e.message, true); throw e; }
    finally { if (btn) { btn.disabled = false; btn.textContent = label; } }
  }

  // ------------------------------------------------------------- routing
  const SCREENS = ["home", "input", "analysis", "location", "dashboard"];
  function go(name) {
    if (!SCREENS.includes(name)) name = "home";
    if (name !== "home" && !app.incident) name = "home";
    SCREENS.forEach((s) => ($(`#screen-${s}`).hidden = s !== name));
    $$(".rail a").forEach((a) => a.classList.toggle("active", a.dataset.nav === name));
    if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
    if (name === "location") initMap();
    if (name === "home") loadIncidents();
    window.scrollTo(0, 0);
  }
  window.addEventListener("hashchange", () => go(location.hash.slice(1)));
  $$("[data-nav]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); app.animating = false; go(a.dataset.nav); }));

  function updateRail() {
    $$(".rail a[data-needs-incident]").forEach((a) => a.classList.toggle("disabled", !app.incident));
  }

  // ------------------------------------------------------------- strip + timer
  function renderStrip() {
    const inc = app.incident;
    $("#stripIncident").hidden = !inc;
    const strip = $("#strip");
    if (!inc) { strip.dataset.level = ""; return; }
    $("#sId").textContent = inc.id;
    $("#sType").textContent = inc.report.incident_type.value || "Unknown";
    $("#sStatus").textContent = inc.status;
    const lvl = inc.priority.level;
    $("#sPrio").textContent = lvl;
    $("#sPrio").dataset.level = lvl;
    strip.dataset.level = lvl;
  }
  setInterval(() => {
    const inc = app.incident;
    if (!inc) return;
    const end = inc.status === "Open" ? Date.now() : Date.parse(inc.closed_at || inc.created_at);
    const s = Math.max(0, Math.floor((end - Date.parse(inc.created_at)) / 1000));
    $("#sTimer").textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  }, 1000);

  // ------------------------------------------------------------- home
  async function loadStatus() {
    try {
      const s = await api("GET", "/api/status");
      app.status = s;
      const live = s.mode === "gemini";
      $("#stripSys").innerHTML = `<span class="mode-pill ${live ? "live" : "demo"}">${live ? "Live AI · " + esc(s.gemini_model) : "Demonstration mode"}</span>`;
      $("#statusList").innerHTML = `
        <dt>Analysis</dt><dd class="${live ? "ok" : "warn"}">${live ? "Gemini (" + esc(s.gemini_model) + ")" : s.gemini_configured ? "Demo rules (forced by RESQAI_DEMO_MODE)" : "Demo rules. Add GEMINI_API_KEY for live AI"}</dd>
        <dt>Speech</dt><dd class="${s.speech_engine ? "ok" : "warn"}">${s.speech_engine ? esc(s.speech_engine) + " · " + esc(s.whisper_model) : "Not installed. Text input only"}</dd>
        <dt>Photo stamps</dt><dd class="${s.photo_ocr || live ? "ok" : "warn"}">${s.photo_ocr ? "Tesseract OCR" : live ? "Read by Gemini" : "Hidden tags only. Install Tesseract to read printed stamps"}</dd>
        <dt>Database</dt><dd class="${s.database ? "ok" : "warn"}">${s.database ? "SQLite ready" : "Unavailable"}</dd>
        <dt>Map</dt><dd class="${window.L ? "ok" : "warn"}">${window.L ? "Leaflet + OpenStreetMap" : "Map library failed to load"}</dd>`;
    } catch (e) {
      $("#statusList").innerHTML = `<dt>Server</dt><dd class="warn">${esc(e.message)}</dd>`;
    }
  }

  async function loadScenarios() {
    app.scenarios = await api("GET", "/api/scenarios");
    $("#scenarioList").innerHTML = app.scenarios.map((s) => `
      <li><div><span class="s-title">${esc(s.title)}</span>
        <span class="s-text">${esc(s.steps.find((x) => x.text).text)}</span></div>
        <button class="btn btn-sm" data-run="${esc(s.id)}">Play call</button></li>`).join("");
    const phrases = app.scenarios.flatMap((s) => s.steps.filter((x) => x.text).map((x) => x.text));
    $("#quickPhrases").innerHTML = [...new Set(phrases)].slice(0, 12)
      .map((p) => `<button class="chip" data-phrase="${esc(p)}">${esc(p.length > 42 ? p.slice(0, 40) + "…" : p)}</button>`).join("");
  }

  async function loadIncidents() {
    try {
      const list = await api("GET", "/api/incidents");
      $("#incidentList").innerHTML = list.length ? list.map((i) => `
        <li><div><span class="i-id num">${esc(i.id)}</span>
          <span class="i-meta">${esc(i.incident_type || "Type unknown")} · ${esc(i.priority)} · ${i.turns} turns · ${esc(i.status)}</span></div>
          <button class="btn btn-sm" data-open="${esc(i.id)}">Open</button></li>`).join("")
        : `<li class="empty">No incidents yet. Start one or play a demonstration call.</li>`;
    } catch (e) { /* status panel already reports server problems */ }
  }

  document.addEventListener("click", async (e) => {
    const run = e.target.closest("[data-run]");
    if (run) return playScenario(run.dataset.run, run);
    const open = e.target.closest("[data-open]");
    if (open) {
      const inc = await busy(open, () => api("GET", `/api/incidents/${open.dataset.open}`));
      setIncident(inc); go("dashboard");
      return;
    }
    const ph = e.target.closest("[data-phrase]");
    if (ph) { $("#stmtText").value = ph.dataset.phrase; selectTab("text"); $("#stmtText").focus(); }
  });

  $("#btnNewIncident").addEventListener("click", (e) => busy(e.currentTarget, async () => {
    const inc = await api("POST", "/api/incidents", { language_hint: $("#newLang").value || null });
    $("#stmtLang").value = $("#newLang").value;
    setIncident(inc, { fresh: true });
    go("input");
    $("#stmtText").focus();
  }));

  async function playScenario(id, btn) {
    const result = await busy(btn, () => api("POST", `/api/scenarios/${id}/run`));
    setIncident(result.incident, { skipTranscript: true });
    go("input");
    await animateTranscript(result.incident.turns);
    if (location.hash === "#input" && app.animating !== null) go("analysis");
  }

  // ------------------------------------------------------------- incident render
  function setIncident(inc, opts = {}) {
    app.incident = inc;
    updateRail();
    renderStrip();
    if (!opts.skipTranscript) renderTranscript(inc.turns);
    renderSuggestion($("#suggestMini"));
    renderAnalysis();
    renderLocation();
    renderDashboard();
  }

  function turnHtml(t, text) {
    const en = t.understanding?.english_interpretation;
    const lang = t.understanding?.label;
    const who = t.speaker === "caller" ? `Caller${lang ? " · " + esc(lang) : ""}${t.source === "voice" ? " · voice" : ""}` : "Operator";
    const showEn = t.speaker === "caller" ? (en && en !== t.text ? en : null) : (t.text_english && t.text_english !== t.text ? t.text_english : null);
    return `<span class="who">${who}</span><span class="txt">${esc(text ?? t.text)}</span>${showEn && text === undefined ? `<span class="en">${esc(showEn)}</span>` : ""}`;
  }

  function renderTranscript(turns) {
    const ol = $("#liveTranscript");
    ol.innerHTML = turns.length ? turns.map((t) => `<li class="turn ${t.speaker}">${turnHtml(t)}</li>`).join("")
      : `<li class="empty">The conversation will appear here.</li>`;
    ol.scrollTop = ol.scrollHeight;
  }

  async function animateTranscript(turns) {
    const ol = $("#liveTranscript");
    ol.innerHTML = "";
    app.animating = true;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    for (const t of turns) {
      if (!app.animating) break;
      const li = document.createElement("li");
      li.className = `turn ${t.speaker}`;
      ol.appendChild(li);
      if (reduced) { li.innerHTML = turnHtml(t); continue; }
      for (let i = 1; i <= t.text.length && app.animating; i += 2) {
        li.innerHTML = turnHtml(t, t.text.slice(0, i));
        li.querySelector(".txt").classList.add("caret");
        ol.scrollTop = ol.scrollHeight;
        await new Promise((r) => setTimeout(r, 16));
      }
      li.innerHTML = turnHtml(t);
      await new Promise((r) => setTimeout(r, 350));
    }
    const finished = app.animating;
    renderTranscript(turns);
    app.animating = finished ? true : null;
    return finished;
  }

  function suggestionHtml(q, compact = false) {
    if (!q) {
      return `<p class="hint">No further question suggested. Review the missing information list${app.incident?.missing?.length ? "" : " (nothing critical is missing)"}.</p>`;
    }
    return `<div class="question">
      ${q.text_local ? `<div class="q-local" lang="${esc(q.language)}">${esc(q.text_local)}</div><div class="q-en">${esc(q.text_english)}</div>`
        : `<div class="q-local">${esc(q.text_english)}</div>`}
      ${compact ? "" : `<div class="q-meta">Why: ${esc(q.reason)} · ${esc(q.priority)} · ${q.engine === "gemini" ? "Gemini" : "demo rules"}</div>`}
      <div class="row">
        <button class="btn btn-primary btn-sm" data-q="asked" data-key="${esc(q.key)}">I asked this</button>
        <button class="btn btn-sm btn-ghost" data-q="skip" data-key="${esc(q.key)}">Skip question</button>
      </div>
      ${compact ? "" : `<p class="hint" style="margin:.6rem 0 0">Asking never needs to hold up dispatch.</p>`}
    </div>`;
  }
  function renderSuggestion(el) { el.innerHTML = app.incident?.turns?.length ? suggestionHtml(app.incident.next_question, true) : ""; }

  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-q]");
    if (!b || !app.incident) return;
    const inc = await busy(b, () => api("POST", `/api/incidents/${app.incident.id}/question`, { action: b.dataset.q, key: b.dataset.key }));
    setIncident(inc);
    toast(b.dataset.q === "asked" ? "Question added to the transcript. Enter the caller's answer next." : "Question skipped.");
    if (b.dataset.q === "asked" && location.hash !== "#input") go("input");
    if (b.dataset.q === "asked") $("#stmtText").focus();
  });

  // ------------------------------------------------------------- analysis screen
  const fmtVal = (v) => (v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length)) ? null : v;

  function evRow(label, value, evidence, conf, verified = true, sub = "") {
    const v = fmtVal(value);
    const evs = [...new Set((Array.isArray(evidence) ? evidence : [evidence]).filter((x) => x && x !== "Operator entry"))];
    return `<div class="ev-row"><div class="f">${esc(label)}</div>
      <div><span class="val ${v ? "" : "unknown"}">${v ? esc(Array.isArray(v) ? v.join(", ") : v) : "Unknown"}</span>
      ${sub ? `<span class="hint" style="display:block">${esc(sub)}</span>` : ""}
      ${evs.map((x) => `<span class="quote">${esc(x)}</span>`).join("")}
      ${verified === false ? `<span class="unverified">Evidence not found in the caller's words. Treat as unconfirmed.</span>` : ""}
      </div><span class="conf" data-c="${esc(v ? conf : "Unknown")}">${esc(v ? conf : "Unknown")}</span></div>`;
  }

  function renderAnalysis() {
    const inc = app.incident;
    if (!inc) return;
    const r = inc.report;
    $("#questionBox").innerHTML = inc.turns.length ? suggestionHtml(inc.next_question)
      : `<p class="hint">Enter the caller's first statement on the Caller input screen.</p>`;

    // contradictions
    $("#contraList").innerHTML = inc.contradictions.length ? inc.contradictions.map((c) => {
      const cls = c.status === "Resolved by operator" ? "resolved" : c.type === "Correction" ? "correction" : "";
      return `<div class="contra ${cls}">
        <div class="contra-head"><span>${esc(c.field.replace(/_/g, " ").replace(/^./, (m) => m.toUpperCase()))}</span>
          <span class="p-badge">${esc(c.type)} · ${esc(c.status)}</span></div>
        <div class="contra-vals">
          <div class="prev"><span class="val">${esc(c.previous_value)}</span><div class="ev">“${esc(c.previous_evidence)}”</div></div>
          <span class="arrow">then</span>
          <div><span class="val">${esc(c.new_value)}</span><div class="ev">“${esc(c.new_evidence)}”</div></div>
        </div>
        ${c.status === "Resolved by operator" ? `<p class="hint" style="margin:0">Operator set: ${esc(c.resolved_value)}</p>` : `
        <p class="att">${esc(c.operator_attention)}</p>
        <div class="row"><button class="btn btn-sm" data-resolve="${c.id}" data-choice="previous">Keep “${esc(c.previous_value)}”</button>
        <button class="btn btn-sm" data-resolve="${c.id}" data-choice="new">Use “${esc(c.new_value)}”</button></div>`}
      </div>`;
    }).join("") : `<p class="hint">No conflicting statements so far. Earlier values are kept here if the caller changes their account.</p>`;

    // missing
    $("#missingList").innerHTML = inc.missing.length ? inc.missing.map((m) => `
      <li><span class="m-field">${esc(m.field)}</span><span class="p-badge" data-p="${esc(m.priority)}">${esc(m.priority)}</span>
      <span class="m-reason">${esc(m.reason)}</span></li>`).join("")
      : `<li class="empty">${inc.turns.length ? "No critical gaps detected. Keep listening for changes." : "Waiting for the first statement."}</li>`;

    // understanding (latest first)
    const callerTurns = inc.turns.filter((t) => t.speaker === "caller").reverse();
    $("#understandingList").innerHTML = callerTurns.length ? callerTurns.map((t) => {
      const u = t.understanding || {};
      return `<div class="und"><div class="orig">${esc(t.original_text || t.text)}</div>
        <dl>
          <dt>Detected language</dt><dd>${esc(u.label)}</dd>
          ${t.source === "voice" ? `<dt>Transcribed text</dt><dd>${esc(t.text)}</dd>` : ""}
          <dt>English meaning</dt><dd>${esc(u.english_interpretation)}</dd>
          ${u.glossed_terms?.length ? `<dt>Glossed words</dt><dd>${u.glossed_terms.map((g) => `${esc(g.term)} = ${esc(g.meaning)}`).join("; ")}</dd>` : ""}
          ${u.unclear_phrases?.length ? `<dt>Unclear</dt><dd class="warn">${u.unclear_phrases.map(esc).join("; ")}</dd>` : ""}
          <dt>Note</dt><dd>${esc(u.interpretation_note)}</dd>
        </dl></div>`;
    }).join("") : `<p class="hint">No caller statements yet.</p>`;

    // extraction
    const loc = r.location;
    const rows = [
      evRow("Emergency type", r.incident_type.value, r.incident_type.evidence, r.incident_type.confidence, r.incident_type.evidence_verified),
      evRow("Location", loc.description, loc.evidence, loc.confidence, true, `${loc.status}${loc.source ? " · " + loc.source : ""}`),
      evRow("Landmarks", loc.landmarks.map((l) => l.name + (l.named ? "" : " (not named)")), loc.landmarks.map((l) => l.evidence), loc.landmarks.length ? "Medium" : "Unknown", loc.landmarks.every((l) => l.evidence_verified !== false)),
      evRow("Roads", (loc.roads || []).map((x) => x.name), (loc.roads || []).map((x) => x.evidence), "Medium"),
      evRow("Victim count", r.victim_count.value, r.victim_count.evidence, r.victim_count.confidence, r.victim_count.evidence_verified, r.victim_count.status),
      ...r.reported_injuries.map((i) => evRow("Reported condition", i.description, i.evidence, i.confidence, i.evidence_verified)),
      r.reported_injuries.length ? "" : evRow("Reported condition", null),
      evRow("Vehicles", r.vehicles.value, r.vehicles.evidence, r.vehicles.confidence),
      ...r.immediate_hazards.value.map((h) => evRow("Immediate hazard", h.description, h.evidence, h.confidence, h.evidence_verified)),
      r.immediate_hazards.value.length ? "" : evRow("Immediate hazards", r.immediate_hazards.status === "Unknown" ? null : r.immediate_hazards.status, r.immediate_hazards.evidence, "Medium"),
      ...r.caller_observations.map((o) => evRow("Caller observation", o.description, o.evidence, "Medium")),
    ];
    $("#extractList").innerHTML = rows.join("");

    // pipeline log for latest turn
    const lastTurn = Math.max(-1, ...inc.pipeline_log.map((p) => p.turn ?? -1));
    const entries = inc.pipeline_log.filter((p) => p.turn === lastTurn);
    $("#pipelineLog").innerHTML = entries.length ? entries.map((p) => `
      <li>${esc(p.stage)}: <span class="eng">${esc(p.engine)}</span>${p.ms != null ? ` · ${p.ms} ms` : ""}
      ${p.error ? `<span class="err">Gemini failed: ${esc(p.error)}</span>` : ""}</li>`).join("")
      : `<li class="empty">No statements processed yet.</li>`;
  }

  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-resolve]");
    if (!b) return;
    const inc = await busy(b, () => api("POST", `/api/incidents/${app.incident.id}/contradictions/${b.dataset.resolve}/resolve`, { choice: b.dataset.choice }));
    setIncident(inc);
    toast("Contradiction resolved. Your choice is now the operator value.");
  });

  // ------------------------------------------------------------- input screen
  function selectTab(name) {
    $$(".tab").forEach((t) => { const on = t.dataset.tab === name; t.classList.toggle("active", on); t.setAttribute("aria-selected", on); });
    $$(".tabpane").forEach((p) => (p.hidden = p.dataset.pane !== name));
  }
  $$(".tab").forEach((t) => t.addEventListener("click", () => selectTab(t.dataset.tab)));

  let pendingVoice = null; // {text, original}
  $("#btnAnalyze").addEventListener("click", (e) => {
    const text = $("#stmtText").value.trim();
    const msg = $("#inputMsg");
    msg.classList.remove("error");
    if (!text) { msg.textContent = "Type or transcribe the caller's words first."; msg.classList.add("error"); return; }
    busy(e.currentTarget, async () => {
      const voice = pendingVoice && pendingVoice.text === text;
      const inc = await api("POST", `/api/incidents/${app.incident.id}/statements`, {
        text, language_hint: $("#stmtLang").value || null,
        source: voice ? "voice" : "text",
        original_text: voice ? pendingVoice.original : null,
      });
      pendingVoice = null;
      $("#stmtText").value = "";
      setIncident(inc);
      msg.textContent = "Analysed. The suggested question is below; full details are on AI analysis.";
    }).catch(() => {});
  });
  $("#stmtText").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) $("#btnAnalyze").click();
  });

  async function sendAudio(blob, filename) {
    const msg = $("#inputMsg");
    msg.classList.remove("error");
    msg.textContent = "Transcribing with Whisper. The first run downloads the model and can take a minute…";
    const fd = new FormData();
    fd.append("audio", blob, filename);
    if ($("#stmtLang").value) fd.append("language", $("#stmtLang").value);
    try {
      const r = await api("POST", "/api/transcribe", fd, true);
      $("#stmtText").value = r.text;
      pendingVoice = { text: r.text, original: r.text };
      selectTab("text");
      msg.textContent = `Transcribed (${r.engine}, detected ${r.detected_language || "?"}${r.language_probability ? " " + Math.round(r.language_probability * 100) + "%" : ""}). Check the text, then analyse.`;
    } catch (e) {
      msg.textContent = e.message;
      msg.classList.add("error");
    }
  }

  let recorder = null, chunks = [], recStart = 0, recTick = null;
  $("#btnRecord").addEventListener("click", async () => {
    const btn = $("#btnRecord");
    if (recorder && recorder.state === "recording") { recorder.stop(); return; }
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      toast("This browser cannot record audio. Upload a file or type instead.", true); return;
    }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch { toast("Microphone permission was denied. Upload a file or type instead.", true); return; }
    chunks = [];
    const type = MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "";
    recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
    recorder.ondataavailable = (ev) => ev.data.size && chunks.push(ev.data);
    recorder.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      clearInterval(recTick);
      btn.setAttribute("aria-pressed", "false");
      $("#recLabel").textContent = "Start recording";
      sendAudio(new Blob(chunks, { type: recorder.mimeType || "audio/webm" }), "recording.webm");
    };
    recorder.start();
    recStart = Date.now();
    btn.setAttribute("aria-pressed", "true");
    $("#recLabel").textContent = "Stop and transcribe";
    recTick = setInterval(() => {
      const s = Math.floor((Date.now() - recStart) / 1000);
      $("#recTime").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    }, 250);
  });
  $("#btnUpload").addEventListener("click", () => {
    const f = $("#audioFile").files[0];
    if (!f) { toast("Choose an audio file first.", true); return; }
    sendAudio(f, f.name);
  });

  // ------------------------------------------------------------- location screen
  function initMap() {
    if (app.map) { setTimeout(() => app.map.invalidateSize(), 50); renderMapLayers(); return; }
    if (!window.L) { $("#mapFallback").hidden = false; $("#map").hidden = true; return; }
    app.map = L.map("map", { zoomControl: true }).setView([12.9716, 77.5946], 12); // default: Bengaluru
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: "&copy; OpenStreetMap contributors",
    }).addTo(app.map);
    app.layers.fix = L.layerGroup().addTo(app.map);
    app.layers.candidates = L.layerGroup().addTo(app.map);
    app.layers.pending = L.layerGroup().addTo(app.map);
    app.map.on("click", (ev) => {
      app.layers.pending.clearLayers();
      const { lat, lng } = ev.latlng;
      const popup = L.popup().setLatLng(ev.latlng).setContent(
        `<div>Place incident pin here?<br><span class="hint">${lat.toFixed(5)}, ${lng.toFixed(5)}</span><br>
         <button class="btn btn-sm btn-primary" id="btnPin" style="margin-top:.4rem">Use this pin</button></div>`);
      app.layers.pending.addLayer(L.circleMarker(ev.latlng, { radius: 7, color: "#4DA3FF" }));
      popup.openOn(app.map);
      setTimeout(() => $("#btnPin")?.addEventListener("click", async () => {
        app.map.closePopup();
        app.layers.pending.clearLayers();
        let address = null;
        try { address = (await api("GET", `/api/geocode/reverse?lat=${lat}&lon=${lng}`)).address; } catch { /* optional */ }
        const inc = await api("POST", `/api/incidents/${app.incident.id}/location`, { source: "Manual pin", lat, lon: lng, address });
        setIncident(inc);
        toast("Pin saved as an approximate location.");
      }), 0);
    });
    setTimeout(() => app.map.invalidateSize(), 50);
    renderMapLayers();
  }

  function renderMapLayers() {
    if (!app.map || !app.incident) return;
    app.layers.fix.clearLayers();
    const f = app.incident.location_fix;
    if (f && f.lat != null) {
      const color = f.status === "Exact" || f.status === "Operator-confirmed" ? "#3CCBA9" : "#F2B53A";
      const m = L.circleMarker([f.lat, f.lon], { radius: 10, color, weight: 3, fillOpacity: .5 })
        .bindPopup(`<strong>${esc(f.source)}</strong><br>${esc(f.label)}<br>${esc(f.address || "")}`);
      app.layers.fix.addLayer(m);
      if (f.accuracy_m) app.layers.fix.addLayer(L.circle([f.lat, f.lon], { radius: f.accuracy_m, color, weight: 1, fillOpacity: .08 }));
      app.map.setView([f.lat, f.lon], Math.max(app.map.getZoom(), 15));
    }
  }

  function renderLocation() {
    const inc = app.incident;
    if (!inc) return;
    const loc = inc.report.location;
    const f = inc.location_fix;
    const status = loc.status;
    const box = $("#locStatus");
    box.dataset.status = status;
    box.innerHTML = `<h2>Location status</h2>
      <div class="ls-status">${status === "Unconfirmed" ? "UNCONFIRMED" : esc(status)}</div>
      <dl>
        <dt>Source</dt><dd>${esc(loc.source || "None yet")}${f?.label ? `<br><span class="hint">${esc(f.label)}</span>` : ""}</dd>
        <dt>Caller said</dt><dd>${esc(loc.description || "No location words yet")}</dd>
        ${f?.lat != null ? `<dt>Coordinates</dt><dd class="num">${f.lat.toFixed(5)}, ${f.lon.toFixed(5)}</dd>` : ""}
        ${f?.accuracy_m ? `<dt>${f.source === "Photo geotag" ? "Tag accuracy" : "GPS accuracy"}</dt><dd>±${Math.round(f.accuracy_m)} m</dd>` : ""}
        ${f?.photo ? `<dt>Photo taken</dt><dd>${f.photo.captured_at ? esc(new Date(f.photo.captured_at).toLocaleString()) : "Unknown time"}</dd>` : ""}
        ${f?.address ? `<dt>${status === "Exact" || status === "Operator-confirmed" ? "Address" : "Map address"}</dt><dd>${esc(f.address)}</dd>` : ""}
        <dt>Confidence</dt><dd>${esc(loc.confidence)}</dd>
      </dl>
      ${f ? `<div class="row">
        ${f.status !== "Operator-confirmed" ? `<button class="btn btn-sm btn-primary" id="btnLocConfirm">Caller confirmed this location</button>` : ""}
        <button class="btn btn-sm btn-ghost" id="btnLocClear">Clear</button></div>` : ""}`;
    $("#btnLocConfirm")?.addEventListener("click", (e) => locAction(e.currentTarget, { action: "confirm" }, "Location marked as confirmed by the caller."));
    $("#btnLocClear")?.addEventListener("click", (e) => locAction(e.currentTarget, { action: "clear" }, "Location cleared. Status is UNCONFIRMED."));

    const chips = [...loc.landmarks.map((l) => l.name), ...(loc.roads || []).map((r) => r.name)];
    $("#landmarkChips").innerHTML = chips.length ? chips.map((c) => `<button class="chip" data-lm="${esc(c)}">${esc(c)}</button>`).join("")
      : `<span class="hint">No landmarks mentioned yet.</span>`;
    renderMapLayers();
  }

  async function locAction(btn, payload, okMsg) {
    const inc = await busy(btn, () => api("POST", `/api/incidents/${app.incident.id}/location`, payload));
    setIncident(inc);
    toast(okMsg);
  }

  document.addEventListener("click", (e) => {
    const c = e.target.closest("[data-lm]");
    if (!c) return;
    const roads = (app.incident.report.location.roads || []).map((r) => r.name);
    $("#lmQuery").value = [c.dataset.lm, ...roads.filter((r) => r !== c.dataset.lm)].join(" ");
    $("#btnLmSearch").click();
  });

  $("#btnGps").addEventListener("click", (e) => {
    const msg = $("#gpsMsg");
    msg.classList.remove("error");
    if (!navigator.geolocation) { msg.textContent = "This browser has no geolocation. Use landmarks or a pin."; msg.classList.add("error"); return; }
    msg.textContent = "Waiting for permission…";
    const btn = e.currentTarget;
    btn.disabled = true;
    navigator.geolocation.getCurrentPosition(async (pos) => {
      const { latitude: lat, longitude: lon, accuracy } = pos.coords;
      msg.textContent = `GPS fix ±${Math.round(accuracy)} m. Looking up the address…`;
      let address = null;
      try { address = (await api("GET", `/api/geocode/reverse?lat=${lat}&lon=${lon}`)).address; } catch { /* optional */ }
      try {
        const inc = await api("POST", `/api/incidents/${app.incident.id}/location`, { source: "GPS", lat, lon, accuracy_m: accuracy, address });
        setIncident(inc);
        msg.textContent = address ? "GPS location saved with address." : "GPS location saved. Address lookup unavailable.";
      } catch (err) { msg.textContent = err.message; msg.classList.add("error"); }
      btn.disabled = false;
    }, (err) => {
      btn.disabled = false;
      msg.classList.add("error");
      msg.textContent = err.code === 1 ? "Permission denied. Use landmarks or place a pin instead."
        : err.code === 3 ? "GPS timed out. Try again, or use landmarks." : "Location unavailable. Use landmarks or a pin.";
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
  });

  // Photo geotag: the server reads EXIF GPS; the preview stays in this browser only.
  function ageText(min) {
    if (min == null) return "unknown";
    if (min < 1) return "just now";
    if (min < 90) return `${min} min ago`;
    if (min < 2880) return `${Math.round(min / 60)} hours ago`;
    return `${Math.round(min / 1440)} days ago`;
  }
  $("#photoFile").addEventListener("change", () => {
    $("#photoResult").hidden = true;
    $("#photoMsg").textContent = "";
  });
  $("#btnPhotoLoc").addEventListener("click", (e) => {
    const f = $("#photoFile").files[0];
    const msg = $("#photoMsg");
    msg.classList.remove("error");
    if (!f) { msg.textContent = "Choose a photo first."; msg.classList.add("error"); return; }
    if (f.size > 25 * 1024 * 1024) { msg.textContent = "Photo is larger than 25 MB."; msg.classList.add("error"); return; }
    msg.textContent = "Reading the location tag…";
    const fd = new FormData();
    fd.append("photo", f, f.name);
    busy(e.currentTarget, async () => {
      try {
        const r = await api("POST", `/api/incidents/${app.incident.id}/photo-location`, fd, true);
        setIncident(r.incident);
        const p = r.photo;
        const prev = $("#photoPreview");
        if (prev.src) URL.revokeObjectURL(prev.src);
        prev.src = URL.createObjectURL(f);
        const stale = p.age_minutes != null && p.age_minutes > 30;
        const stamp = (p.method || "").startsWith("stamp");
        $("#photoMeta").innerHTML = `
          <dt>Found by</dt><dd>${esc(p.method_label || "Hidden GPS tag")}</dd>
          <dt>Coordinates</dt><dd class="num">${p.lat.toFixed(5)}, ${p.lon.toFixed(5)}</dd>
          ${p.stamp_coordinates ? `<dt>Stamp read as</dt><dd>${esc(p.stamp_coordinates)}</dd>` : ""}
          ${p.stamp_address ? `<dt>Stamp address</dt><dd>${esc(p.stamp_address)}</dd>` : ""}
          ${p.stamp_datetime ? `<dt>Stamp time</dt><dd>${esc(p.stamp_datetime)}</dd>` : ""}
          ${p.captured_at || !stamp ? `<dt>Taken</dt><dd class="${stale || p.age_minutes == null ? "stale" : ""}">${p.captured_at ? esc(new Date(p.captured_at).toLocaleString()) + " · " + esc(ageText(p.age_minutes)) : "Time not recorded in photo"}</dd>` : ""}
          ${p.accuracy_m ? `<dt>Accuracy</dt><dd>±${Math.round(p.accuracy_m)} m</dd>` : ""}
          ${p.altitude_m != null ? `<dt>Altitude</dt><dd>${p.altitude_m} m</dd>` : ""}
          ${p.device ? `<dt>Camera</dt><dd>${esc(p.device)}</dd>` : ""}
          <dt>Address</dt><dd>${esc(r.address || "Address lookup unavailable")}</dd>`;
        $("#photoResult").hidden = false;
        msg.textContent = stamp
          ? "Read from the printed stamp. Compare the numbers with the photo, then confirm with the caller."
          : stale
          ? "Location read, but the photo is old. Confirm the caller is still at this place."
          : "Location read from the photo. Confirm with the caller before relying on it.";
      } catch (err) {
        $("#photoResult").hidden = true;
        msg.textContent = err.message;
        msg.classList.add("error");
        throw err;
      }
    }).catch(() => {});
  });

  $("#btnTypedCoords").addEventListener("click", (e) => {
    const text = $("#typedCoords").value.trim();
    const msg = $("#photoMsg");
    msg.classList.remove("error");
    if (!text) { msg.textContent = "Type the coordinates first."; msg.classList.add("error"); return; }
    busy(e.currentTarget, async () => {
      try {
        const r = await api("POST", `/api/incidents/${app.incident.id}/coordinates`, { text });
        setIncident(r.incident);
        msg.textContent = `Using ${r.lat.toFixed(5)}, ${r.lon.toFixed(5)}${r.address ? " · " + r.address : ""}. Confirm with the caller.`;
        $("#typedCoords").value = "";
      } catch (err) { msg.textContent = err.message; msg.classList.add("error"); throw err; }
    }).catch(() => {});
  });
  $("#typedCoords").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#btnTypedCoords").click(); });

  $("#btnLmSearch").addEventListener("click", (e) => {
    const q = $("#lmQuery").value.trim();
    if (q.length < 3) { toast("Enter at least 3 characters.", true); return; }
    busy(e.currentTarget, async () => {
      const c = app.map?.getCenter();
      const r = await api("GET", `/api/geocode/search?q=${encodeURIComponent(q)}${c ? `&lat=${c.lat}&lon=${c.lng}` : ""}`);
      app.layers.candidates?.clearLayers();
      $("#lmResults").innerHTML = r.results.length ? r.results.map((x, i) => `
        <li><div>${esc(x.name)}<span class="r-addr">${esc(x.address)}</span></div>
        <button class="btn btn-sm" data-cand="${i}">Use as candidate</button></li>`).join("")
        + `<li class="empty hint">${esc(r.note)}</li>`
        : `<li class="empty">No matches. Try another spelling, or place a pin on the map.</li>`;
      app.lmResults = r.results;
      if (app.map && r.results.length) {
        r.results.forEach((x) => app.layers.candidates.addLayer(
          L.circleMarker([x.lat, x.lon], { radius: 6, color: "#A2B3D0", dashArray: "3" }).bindPopup(esc(x.name))));
        app.map.fitBounds(L.latLngBounds(r.results.map((x) => [x.lat, x.lon])).pad(0.3), { maxZoom: 16 });
      }
    }).catch(() => {});
  });

  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-cand]");
    if (!b) return;
    const x = app.lmResults[+b.dataset.cand];
    await locAction(b, { source: "Landmark candidate", lat: x.lat, lon: x.lon, address: x.address },
      "Saved as a landmark candidate. Confirm it with the caller.");
    app.layers.candidates?.clearLayers();
  });

  $("#btnManualLoc").addEventListener("click", (e) => {
    const t = $("#manualLoc").value.trim();
    if (!t) { toast("Type the approximate location first.", true); return; }
    const f = app.incident.location_fix;
    locAction(e.currentTarget, { source: "Manual entry", address: t, lat: f?.lat ?? null, lon: f?.lon ?? null },
      "Approximate location saved.").then(() => ($("#manualLoc").value = "")).catch(() => {});
  });

  // ------------------------------------------------------------- dashboard
  const FIELD_DEFS = [
    { key: "incident_type", label: "Emergency type", kind: "text" },
    { key: "location_description", label: "Location", kind: "text" },
    { key: "victim_count", label: "Number of victims", kind: "number" },
    { key: "reported_injuries", label: "Injuries reported", kind: "list" },
    { key: "vehicles", label: "Vehicles involved", kind: "list" },
    { key: "immediate_hazards", label: "Immediate hazards", kind: "list" },
  ];

  function fieldModel(key) {
    const r = app.incident.report;
    const edit = app.incident.operator_edits[key];
    switch (key) {
      case "incident_type": return { value: r.incident_type.value, evidence: r.incident_type.evidence, sub: r.incident_type.status, edit };
      case "location_description": {
        const l = r.location;
        const sub = `${l.status === "Unconfirmed" ? "UNCONFIRMED" : l.status}${l.source ? " · " + l.source : ""}${l.latitude != null ? ` · ${l.latitude.toFixed(5)}, ${l.longitude.toFixed(5)}` : ""}${l.accuracy_m ? ` ±${Math.round(l.accuracy_m)} m` : ""}`;
        return { value: l.description || l.candidate_address, evidence: l.evidence, sub, edit };
      }
      case "victim_count": return { value: r.victim_count.value, evidence: r.victim_count.evidence, sub: r.victim_count.status, edit };
      case "reported_injuries": return { value: r.reported_injuries.map((i) => i.description), evidence: r.reported_injuries.map((i) => i.evidence).filter((x) => x && x !== "Operator entry").filter((x, i, a) => a.indexOf(x) === i).join(" | "), sub: r.injuries_status, edit };
      case "vehicles": return { value: r.vehicles.value, evidence: (r.vehicles.evidence || []).filter((x) => x && x !== "Operator entry").filter((x, i, a) => a.indexOf(x) === i).join(" | "), sub: r.vehicles.status, edit };
      case "immediate_hazards": {
        const h = r.immediate_hazards;
        return { value: h.value.length ? h.value.map((x) => x.description) : (h.status === "None reported by caller" ? ["None reported by caller"] : []), evidence: h.value.map((x) => x.evidence).filter((x) => x && x !== "Operator entry").filter((x, i, a) => a.indexOf(x) === i).join(" | ") || h.evidence, sub: h.status, edit };
      }
    }
  }

  function renderDashboard() {
    const inc = app.incident;
    if (!inc) return;
    $("#fieldList").innerHTML = FIELD_DEFS.map((d) => {
      const m = fieldModel(d.key);
      const empty = m.value === null || m.value === undefined || (Array.isArray(m.value) && !m.value.length);
      const state = m.edit ? (m.edit.action === "unknown" ? "unk" : "op") : empty ? "unk" : "ai";
      const tag = state === "op" ? `<span class="tag tag-op">${m.edit.action === "edit" ? "Operator-edited" : "Operator-confirmed"}</span>`
        : state === "unk" ? `<span class="tag tag-unk">${m.edit ? "Marked unknown" : "Unknown"}</span>` : `<span class="tag tag-ai">AI suggestion</span>`;
      const val = empty ? `<span class="f-val unknown">Unknown</span>`
        : Array.isArray(m.value) ? `<div class="f-val"><ul>${m.value.map((v) => `<li>${esc(v)}</li>`).join("")}</ul></div>`
        : `<div class="f-val">${esc(m.value)}</div>`;
      return `<div class="field ${state}">
        <div class="f-name">${esc(d.label)}<br>${tag}</div>
        <div>${val}${m.sub ? `<span class="f-sub">${esc(m.sub)}</span>` : ""}${m.evidence && state !== "op" ? `<span class="f-sub">“${esc(m.evidence)}”</span>` : ""}</div>
        <div class="f-actions">
          ${!empty && state !== "op" ? `<button class="btn btn-sm" data-field="${d.key}" data-act="confirm">Confirm</button>` : ""}
          <button class="btn btn-sm" data-field="${d.key}" data-act="edit">Edit</button>
          ${state !== "unk" || !m.edit ? `<button class="btn btn-sm btn-ghost" data-field="${d.key}" data-act="unknown">Mark unknown</button>` : ""}
        </div></div>`;
    }).join("") + `<p class="hint" style="margin-top:.4rem">Location is set on the Location screen (GPS, landmark, or pin). Here you can correct the description.</p>`;

    const ind = inc.priority.indicators;
    $("#indicatorList").innerHTML = ind.length ? ind.map((i) => `
      <li><span class="prio" data-level="${esc(i.level)}">${esc(i.level)}</span>
      <div>${esc(i.label)}<span class="ev">“${esc(i.evidence)}”</span></div></li>`).join("")
      : `<li class="empty">Unassessed. No serious indicators in the caller's words yet.</li>`;

    const alerts = [
      ...inc.contradiction_alerts.map((c) => `Conflicting ${c.field.replace(/_/g, " ")}: “${c.previous_value}” vs “${c.new_value}”. Resolve on AI analysis.`),
      ...(inc.operator_alerts || []),
      ...(inc.report.evidence_flags || []).map((f) => `${f}: AI evidence was not found in the caller's words.`),
      ...(inc.report.location.status === "Unconfirmed" && inc.turns.length ? ["Location is UNCONFIRMED."] : []),
    ];
    $("#alertsPanel").hidden = !alerts.length;
    $("#alertList").innerHTML = alerts.map((a) => `<li>${esc(a)}</li>`).join("");
    $("#jsonView").textContent = JSON.stringify(inc.summary_json, null, 2);
    $("#btnCloseIncident").disabled = inc.status !== "Open";
  }

  let editing = null;
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-field]");
    if (!b) return;
    const key = b.dataset.field, act = b.dataset.act;
    const def = FIELD_DEFS.find((d) => d.key === key);
    if (act === "edit") {
      const m = fieldModel(key);
      editing = key;
      $("#editTitle").textContent = `Edit ${def.label.toLowerCase()}`;
      $("#editHint").textContent = def.kind === "list" ? "One item per line." : def.kind === "number" ? "Whole number." : "";
      $("#editValue").value = Array.isArray(m.value) ? m.value.filter((v) => v !== "None reported by caller").join("\n") : (m.value ?? "");
      $("#editDialog").showModal();
      $("#editValue").focus();
      return;
    }
    const inc = await busy(b, () => api("POST", `/api/incidents/${app.incident.id}/fields/${key}`, { action: act }));
    setIncident(inc);
    toast(act === "confirm" ? `${def.label} confirmed.` : `${def.label} marked unknown. Related questions are skipped.`);
  });

  $("#editDialog").addEventListener("close", async () => {
    if ($("#editDialog").returnValue !== "save" || !editing) return;
    const key = editing; editing = null;
    try {
      const inc = await api("POST", `/api/incidents/${app.incident.id}/fields/${key}`, { action: "edit", value: $("#editValue").value });
      setIncident(inc);
      toast("Saved as operator value.");
    } catch (err) { toast(err.message, true); }
  });

  $("#btnCloseIncident").addEventListener("click", (e) => busy(e.currentTarget, async () => {
    const inc = await api("POST", `/api/incidents/${app.incident.id}/close`);
    inc.closed_at = new Date().toISOString();
    setIncident(inc);
    toast("Incident closed.");
  }).catch(() => {}));

  $("#btnReport").addEventListener("click", (e) => busy(e.currentTarget, async () => {
    const rep = await api("POST", `/api/incidents/${app.incident.id}/report`);
    app.lastReport = rep;
    renderReport(rep);
    $("#reportDialog").showModal();
  }).catch(() => {}));

  function list(title, items) {
    return `<div class="rep-section"><h3>${esc(title)}</h3>${items.length ? `<ul>${items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : `<p class="hint">None.</p>`}</div>`;
  }
  function renderReport(r) {
    $("#reportBody").innerHTML = `
      <p class="hint">${esc(r.incident_id)} · generated ${esc(new Date(r.generated_at).toLocaleString())} · languages: ${esc(r.languages.join(", ") || "n/a")} · summary by ${esc(r.summary_engine)}</p>
      <p class="rep-summary">${esc(r.summary)}</p>
      <div class="rep-section"><h3>Location</h3><p>${esc(r.location_status)}</p></div>
      <div class="rep-section"><h3>Facts and their source</h3>
        <div style="overflow-x:auto"><table class="rep-facts"><thead><tr><th>Field</th><th>Value</th><th>Source</th><th>Evidence</th><th>Confidence</th></tr></thead>
        <tbody>${r.facts.map((f) => `<tr><td>${esc(f.label)}</td><td>${esc(f.value)}</td><td>${esc(f.source)}</td><td>${esc(f.evidence || "")}</td><td>${esc(f.confidence)}</td></tr>`).join("") || `<tr><td colspan="5" class="hint">No facts recorded.</td></tr>`}</tbody></table></div></div>
      ${list("Preliminary indicators (" + r.overall_indicator + ")", r.indicators)}
      ${list("Contradictions", r.contradictions)}
      ${list("Uncertain", r.uncertain)}
      ${list("Missing", r.missing)}
      ${list("AI suggestions (not facts)", r.ai_suggestions)}
      <p class="rep-disclaimer">${esc(r.disclaimer)}</p>`;
  }
  $("#btnCloseDialog").addEventListener("click", () => $("#reportDialog").close());
  $("#btnPrintReport").addEventListener("click", () => window.print());
  $("#btnDownloadReport").addEventListener("click", () => {
    if (!app.lastReport) return;
    const blob = new Blob([JSON.stringify(app.lastReport, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${app.lastReport.incident_id}-report.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });

  // ------------------------------------------------------------- boot
  (async function boot() {
    updateRail();
    await loadStatus();
    try { await loadScenarios(); } catch (e) { toast(e.message, true); }
    await loadIncidents();
    go(location.hash.slice(1) || "home");
  })();
})();
