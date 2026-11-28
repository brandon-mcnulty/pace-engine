import io
import json
import os
import statistics
import tempfile
import threading
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from flask import Flask, jsonify, request
from garminconnect import Garmin
import run_engine as eng

app = Flask(__name__)
FIT_DIR = Path("./fit_files")
FIT_DIR.mkdir(exist_ok=True)
TOKENSTORE = str(Path.home() / ".garminconnect")

WX_CACHE_FILE = FIT_DIR / "weather_cache.json"
try:
    WX_CACHE = json.loads(WX_CACHE_FILE.read_text()) if WX_CACHE_FILE.exists() else {}
except Exception:
    WX_CACHE = {}


def save_wx_cache():
    try:
        WX_CACHE_FILE.write_text(json.dumps(WX_CACHE))
    except Exception:
        pass


def safe_parse(path, surface, shoe):
    try:
        return eng.parse_fit_file(path, surface=surface, shoe=shoe, weather_cache=WX_CACHE)
    except Exception as e:
        print(f"skipped {Path(path).name}: {e}")
        return None


PENDING_MFA = {}
MFA_LOCK = threading.Lock()

HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Pace Engine — Performance & Race Predictor</title>
  <style>
    :root { --bg: #0b0f17; --card: #131a26; --border: #232f42; --text: #e8eef7; --muted: #8b9bb4; --accent: #38bdf8; --green: #22c55e; --amber: #f59e0b; --red: #ef4444; --purple: #a855f7; }
    * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--text); padding: 32px 20px; }
    .wrap { max-width: 920px; margin: 0 auto; }
    h1 { margin: 0 0 6px; font-size: 26px; letter-spacing: -0.5px; }
    h2 { margin: 0 0 12px; font-size: 16px; color: var(--text); }
    .sub { color: var(--muted); margin: 0 0 24px; font-size: 14px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 20px; margin-bottom: 18px; }
    .controls { display: flex; gap: 12px; flex-wrap: wrap; align-items: end; margin-bottom: 14px; }
    .field { flex: 1; min-width: 140px; }
    .field label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 6px; }
    .field input, select { width: 100%; background: #0b0f17; border: 1px solid var(--border); color: var(--text); padding: 8px 10px; border-radius: 8px; font-size: 14px; }
    .dropzone { border: 2px dashed var(--border); border-radius: 10px; padding: 28px; text-align: center; cursor: pointer; transition: 0.15s; }
    .dropzone:hover, .dropzone.drag { border-color: var(--accent); background: rgba(56, 189, 248, 0.06); }
    .file-row { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 10px 0; border-bottom: 1px solid var(--border); font-size: 14px; }
    .file-row:last-child { border-bottom: none; }
    .file-tags { display: flex; gap: 8px; align-items: center; }
    .file-tags select { width: auto; }
    .remove-btn { background: transparent; color: var(--muted); border: 1px solid var(--border); padding: 4px 8px; border-radius: 6px; cursor: pointer; font-size: 12px; }
    .remove-btn:hover { color: var(--red); border-color: var(--red); }
    button.primary { background: var(--accent); color: #06101c; border: none; padding: 11px 20px; border-radius: 8px; font-weight: 600; font-size: 14px; cursor: pointer; width: 100%; margin-top: 8px; }
    button.primary:disabled { opacity: 0.5; cursor: not-allowed; }
    .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin-bottom: 18px; }
    .kpi { background: #0e1420; border: 1px solid var(--border); border-radius: 10px; padding: 14px; }
    .kpi-label { font-size: 12px; color: var(--muted); }
    .kpi-val { font-size: 26px; font-weight: 700; margin: 4px 0 2px; color: var(--accent); }
    .kpi-sub { font-size: 12px; color: var(--muted); }
    table { width: 100%; border-collapse: collapse; font-size: 14px; }
    th, td { text-align: left; padding: 11px 8px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-weight: 500; font-size: 12px; text-transform: uppercase; }
    .badge { padding: 3px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; }
    .HIGH { background: rgba(34, 197, 94, 0.15); color: var(--green); }
    .MEDIUM { background: rgba(245, 158, 11, 0.15); color: var(--amber); }
    .LOW { background: rgba(239, 68, 68, 0.15); color: var(--red); }
    .tier-badge { display: inline-block; min-width: 28px; text-align: center; padding: 3px 8px; border-radius: 6px; font-size: 12px; font-weight: 800; }
    .tier-S { background: rgba(168, 85, 247, 0.2); color: #d8b4fe; border: 1px solid rgba(168, 85, 247, 0.45); }
    .tier-A { background: rgba(34, 197, 94, 0.18); color: #86efac; border: 1px solid rgba(34, 197, 94, 0.4); }
    .tier-B { background: rgba(56, 189, 248, 0.18); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.4); }
    .tier-C { background: rgba(245, 158, 11, 0.18); color: #fcd34d; border: 1px solid rgba(245, 158, 11, 0.4); }
    .tier-D { background: rgba(249, 115, 22, 0.18); color: #fdba74; border: 1px solid rgba(249, 115, 22, 0.4); }
    .tier-F { background: rgba(239, 68, 68, 0.2); color: #fca5a5; border: 1px solid rgba(239, 68, 68, 0.45); }
    .tier-box { margin-top: 22px; padding-top: 18px; border-top: 1px solid var(--border); }
    .tier-header { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
    #results { display: none; }
    #mfaBox { display: none; margin-bottom: 12px; }
    .audit { font-size: 12px; color: var(--muted); margin-top: 12px; }
    .race-row { flex-wrap: wrap; justify-content: flex-start; }
    .race-row input, .race-row select { background: #0b0f17; border: 1px solid var(--border); color: var(--text); padding: 8px; border-radius: 8px; font-size: 13px; }
    .warn { font-size: 12px; color: var(--amber); margin-top: 8px; }
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Pace Engine</h1>
    <p class="sub">Sync directly from Garmin Connect or drop local <code>.fit</code> / <code>.zip</code> files.</p>

    <div class="card">
      <h2>Athlete Profile</h2>
      <div class="controls" style="margin-bottom: 0;">
        <div class="field"><label>Max HR (bpm)</label><input id="hrMax" type="number" value="198" /></div>
        <div class="field"><label>Resting HR (bpm)</label><input id="hrRest" type="number" value="48" /></div>
      </div>
    </div>

    <div class="card">
      <h2>Sync from Garmin Connect</h2>
      <div class="controls">
        <div class="field"><label>Garmin Email</label><input id="gEmail" type="email" placeholder="you@example.com" /></div>
        <div class="field"><label>Garmin Password</label><input id="gPass" type="password" placeholder="••••••••" /></div>
        <div class="field" style="max-width: 120px;"><label>Days</label><input id="gDays" type="number" value="30" min="7" max="90" /></div>
      </div>
      <div id="mfaBox" class="controls" style="margin-bottom: 12px;">
        <div class="field" style="max-width: 220px;">
          <label>6-Digit Garmin MFA Code</label>
          <input id="gMfa" type="text" inputmode="numeric" maxlength="10" placeholder="123456" />
        </div>
        <div class="field" style="color: var(--amber); font-size: 13px;">
          Garmin requested a verification code—enter it and click Sync again.
        </div>
      </div>
      <button id="syncBtn" class="primary">Sync & Analyze Last 30 Days</button>
      <div class="audit">Credentials stay local on your Mac and are sent directly to Garmin Connect (never saved to disk).</div>
    </div>

    <div class="card">
      <h2>Or Upload Manual Files</h2>
      <div id="dropzone" class="dropzone">
        <strong>Drag & drop .fit or .zip files here</strong> or click to browse
        <input id="fileInput" type="file" accept=".fit,.zip" multiple hidden />
      </div>
      <div id="fileList" style="margin-top: 14px;"></div>
      <button id="runBtn" class="primary" disabled>Run Performance Engine on Uploaded Files</button>
    </div>

    <div class="card">
      <h2>Recent Races (optional, but this is what makes predictions accurate)</h2>
      <div class="audit" style="margin: 0 0 10px;">Training files can't show all-out efforts, so add 1-5 races from the last ~90 days. If the race was in spikes or super shoes, set the shoe so the engine doesn't double-count.</div>
      <div id="raceRows"></div>
      <button id="addRaceBtn" type="button" class="remove-btn" style="margin-top: 8px;">+ Add race</button>
    </div>

    <div id="results" class="card">
      <div class="kpi-grid">
        <div class="kpi"><div class="kpi-label">Performance VDOT</div><div class="kpi-val" id="vdotVal">—</div><div class="kpi-sub" id="vdotSub">—</div></div>
        <div class="kpi"><div class="kpi-label">HR-Based VO2 Max</div><div class="kpi-val" id="vo2Val">—</div><div class="kpi-sub" id="vo2Sub">—</div></div>
        <div class="kpi"><div class="kpi-label">Threshold Pace</div><div class="kpi-val" id="ltpVal">—</div><div class="kpi-sub" id="csSub">—</div></div>
        <div class="kpi"><div class="kpi-label">Running Economy</div><div class="kpi-val" id="econVal">—</div><div class="kpi-sub">HR-banded EF index (0-100)</div></div>
        <div class="kpi"><div class="kpi-label">Neuromuscular Stiffness</div><div class="kpi-val" id="stiffVal">—</div><div class="kpi-sub">GCT at ~6:00/mi</div></div>
      </div>

      <table>
        <thead><tr><th>Event</th><th>Predicted Time</th><th>Goal Pace</th><th>Confidence</th><th>Model Note</th></tr></thead>
        <tbody id="predBody"></tbody>
      </table>

      <div class="tier-box">
        <div class="tier-header">
          <div>
            <h2 style="margin: 0;">S / A / B / C / D / F Tier Breakdown</h2>
            <div class="kpi-sub" id="tierSub">Select an event to inspect tier times and paces.</div>
          </div>
          <div style="min-width: 180px;">
            <select id="tierEventSelect" aria-label="Select race event for tier breakdown"></select>
          </div>
        </div>
        <table>
          <thead><tr><th>Tier</th><th>Outcome</th><th>Target Time</th><th>Target Pace</th><th>Spread</th><th>Notes</th></tr></thead>
          <tbody id="tierBody"></tbody>
        </table>
      </div>

      <div class="audit" id="auditText"></div>
      <div class="warn" id="warnText"></div>
    </div>
  </div>

  <script>
    const dropzone = document.getElementById("dropzone");
    const fileInput = document.getElementById("fileInput");
    const fileList = document.getElementById("fileList");
    const runBtn = document.getElementById("runBtn");
    const syncBtn = document.getElementById("syncBtn");
    const gDays = document.getElementById("gDays");
    const mfaBox = document.getElementById("mfaBox");
    const gMfa = document.getElementById("gMfa");
    const tierEventSelect = document.getElementById("tierEventSelect");
    const tierBody = document.getElementById("tierBody");
    const tierSub = document.getElementById("tierSub");
    let selectedFiles = [];
    let currentPredictions = [];

    gDays.oninput = () => { syncBtn.textContent = `Sync & Analyze Last ${gDays.value || 30} Days`; };

    dropzone.onclick = () => fileInput.click();
    dropzone.ondragover = (e) => { e.preventDefault(); dropzone.classList.add("drag"); };
    dropzone.ondragleave = () => dropzone.classList.remove("drag");
    dropzone.ondrop = (e) => { e.preventDefault(); dropzone.classList.remove("drag"); addFiles(e.dataTransfer.files); };
    fileInput.onchange = (e) => addFiles(e.target.files);

    function addFiles(files) {
      for (const f of files) {
        const lower = f.name.toLowerCase();
        if ((lower.endsWith(".fit") || lower.endsWith(".zip")) && !selectedFiles.some(x => x.name === f.name)) {
          selectedFiles.push(f);
        }
      }
      renderFiles();
    }

    function removeFile(idx) { selectedFiles.splice(idx, 1); renderFiles(); }

    function renderFiles() {
      runBtn.disabled = selectedFiles.length === 0;
      fileList.innerHTML = selectedFiles.map((f, i) => `
        <div class="file-row">
          <span>${f.name}</span>
          <div class="file-tags">
            <select id="surf-${i}">
              <option value="road">Road</option><option value="track">Track</option>
              <option value="cinder">Cinder</option><option value="trail">Trail</option><option value="grass">Grass/XC</option>
            </select>
            <select id="shoe-${i}">
              <option value="trainer">Daily Trainer</option><option value="tempo">Tempo Shoe</option>
              <option value="supershoe">Super Shoe</option><option value="spikes">Super Spikes</option>
            </select>
            <button class="remove-btn" onclick="removeFile(${i})">✕</button>
          </div>
        </div>
      `).join("");
    }

    function num(x, d) { return x === null || x === undefined ? "—" : Number(x).toFixed(d); }

    function renderTierTable(eventName) {
      const pred = currentPredictions.find(p => p.event === eventName) || currentPredictions[0];
      if (!pred || !pred.tiers) {
        tierBody.innerHTML = "";
        tierSub.textContent = "No race predictions available.";
        return;
      }
      tierSub.textContent = `${pred.event} baseline prediction: ${pred.time} (${pred.pace})`;
      tierBody.innerHTML = pred.tiers.map(t => {
        const deltaStr = t.tier === "F"
          ? `>${(t.delta_pct - 2.5).toFixed(1)}%`
          : (t.delta_pct === 0 ? "0.0%" : `${t.delta_pct > 0 ? "+" : ""}${t.delta_pct.toFixed(1)}%`);
        return `
          <tr>
            <td><span class="tier-badge tier-${t.tier}">${t.tier}</span></td>
            <td><strong>${t.label}</strong></td>
            <td><strong>${t.time}</strong></td>
            <td>${t.pace}</td>
            <td>${deltaStr}</td>
            <td style="color: var(--muted)">${t.note}</td>
          </tr>
        `;
      }).join("");
    }

    tierEventSelect.onchange = () => renderTierTable(tierEventSelect.value);

    function renderResults(data) {
      document.getElementById("vdotVal").textContent = num(data.vdot, 1);
      document.getElementById("vdotSub").textContent = data.fitness_basis || "";
      document.getElementById("vo2Val").textContent = num(data.vo2max_hr_based, 1);
      document.getElementById("vo2Sub").textContent = data.vo2max_hr_based ? `median of ${data.vo2_runs_used} steady runs` : "needs 3+ steady runs with clean HR";
      document.getElementById("ltpVal").textContent = data.threshold_pace || "—";
      document.getElementById("csSub").textContent = data.critical_speed_pace ? `Training CS: ${data.critical_speed_pace} (lower bound)` : "—";
      document.getElementById("econVal").textContent = data.economy_index === null ? "—" : `${data.economy_index}/100`;
      document.getElementById("stiffVal").textContent = data.stiffness_index === null ? "—" : `${data.stiffness_index}/100`;
      document.getElementById("auditText").textContent =
        `Analyzed ${data.runs_analyzed} runs • Filtered ${num(data.hr_lock_pct, 1)}% of HR data for optical Cadence Lock.`;
      document.getElementById("warnText").innerHTML = (data.warnings || []).map(w => `<div>⚠ ${w}</div>`).join("");

      currentPredictions = data.predictions || [];
      document.getElementById("predBody").innerHTML = currentPredictions.map(p => `
        <tr>
          <td><strong>${p.event}</strong></td>
          <td><strong>${p.time}</strong></td>
          <td>${p.pace}</td>
          <td><span class="badge ${p.confidence}">${p.confidence}</span></td>
          <td style="color: var(--muted)">${p.note}</td>
        </tr>
      `).join("");

      const prevSelected = tierEventSelect.value;
      tierEventSelect.innerHTML = currentPredictions.map(p => `<option value="${p.event}">${p.event}</option>`).join("");
      if (currentPredictions.some(p => p.event === prevSelected)) {
        tierEventSelect.value = prevSelected;
      }
      renderTierTable(tierEventSelect.value);
      document.getElementById("results").style.display = "block";
    }

    const raceRows = document.getElementById("raceRows");
    const DISTS = [["1500m", 1500], ["Mile", 1609.34], ["3000m", 3000], ["5K", 5000], ["8K", 8000], ["10K", 10000], ["Half marathon", 21097.5]];

    function addRace() {
      const row = document.createElement("div");
      row.className = "file-row race-row";
      row.innerHTML = `
        <input type="date" class="r-date" />
        <select class="r-dist">${DISTS.map(d => `<option value="${d[1]}">${d[0]}</option>`).join("")}</select>
        <input type="text" class="r-time" placeholder="mm:ss" style="width: 90px" />
        <select class="r-surf">
          <option value="road">Road</option><option value="track">Track</option><option value="cinder">Cinder</option>
          <option value="trail">Trail</option><option value="grass">Grass/XC</option>
        </select>
        <select class="r-shoe">
          <option value="trainer">Daily Trainer</option><option value="tempo">Tempo Shoe</option>
          <option value="supershoe">Super Shoe</option><option value="spikes">Spikes</option>
        </select>
        <select class="r-weight"><option value="1">Full effort</option><option value="0.5">Off day / sick</option></select>
        <button type="button" class="remove-btn">✕</button>`;
      row.querySelector(".remove-btn").onclick = () => row.remove();
      raceRows.appendChild(row);
    }

    function collectRaces() {
      const out = [];
      raceRows.querySelectorAll(".race-row").forEach(row => {
        const date = row.querySelector(".r-date").value;
        const time = row.querySelector(".r-time").value.trim();
        if (!date || !time) return;
        out.push({
          date, time,
          distance_m: parseFloat(row.querySelector(".r-dist").value),
          surface: row.querySelector(".r-surf").value,
          shoe: row.querySelector(".r-shoe").value,
          weight: parseFloat(row.querySelector(".r-weight").value),
        });
      });
      return out;
    }

    document.getElementById("addRaceBtn").onclick = addRace;

    syncBtn.onclick = async () => {
      const email = document.getElementById("gEmail").value.trim();
      const password = document.getElementById("gPass").value;
      const mfa_code = gMfa.value.trim();
      const days = parseInt(gDays.value || "30", 10);
      if (!email || !password) return alert("Enter your Garmin Connect email and password.");

      syncBtn.disabled = true;
      syncBtn.textContent = "Logging in & pulling .fit files from Garmin...";
      try {
        const res = await fetch("/sync-garmin", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email,
            password,
            mfa_code,
            days,
            hr_max: document.getElementById("hrMax").value,
            hr_rest: document.getElementById("hrRest").value,
            races: collectRaces(),
          }),
        });
        const data = await res.json();
        if (res.status === 428 || data.mfa_required) {
          mfaBox.style.display = "flex";
          gMfa.focus();
          throw new Error(data.error || "Enter the 6-digit Garmin verification code.");
        }
        if (!res.ok) throw new Error(data.error || "Garmin sync failed");
        mfaBox.style.display = "none";
        gMfa.value = "";
        renderResults(data);
      } catch (err) {
        alert(err.message);
      } finally {
        syncBtn.disabled = false;
        syncBtn.textContent = `Sync & Analyze Last ${days} Days`;
      }
    };

    runBtn.onclick = async () => {
      runBtn.disabled = true;
      runBtn.textContent = "Analyzing files & fetching weather...";
      const fd = new FormData();
      const meta = {};
      selectedFiles.forEach((f, i) => {
        fd.append("files", f);
        meta[f.name] = {
          surface: document.getElementById(`surf-${i}`).value,
          shoe: document.getElementById(`shoe-${i}`).value,
        };
      });
      fd.append("metadata", JSON.stringify(meta));
      fd.append("hr_max", document.getElementById("hrMax").value);
      fd.append("hr_rest", document.getElementById("hrRest").value);
      fd.append("races", JSON.stringify(collectRaces()));

      try {
        const res = await fetch("/analyze", { method: "POST", body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Analysis failed");
        renderResults(data);
      } catch (err) {
        alert(err.message);
      } finally {
        runBtn.disabled = false;
        runBtn.textContent = "Run Performance Engine on Uploaded Files";
      }
    };
  </script>
</body>
</html>
"""


def build_report(runs, races):
    """All modeling lives in run_engine.build_report; this just keeps the call site stable."""
    return eng.build_report(runs, races)


def login_garmin(email, password, mfa_code=""):
    key = email.lower().strip()

    if not mfa_code:
        try:
            cached = Garmin()
            cached.login(TOKENSTORE)
            return cached, None
        except Exception:
            pass

    if mfa_code:
        with MFA_LOCK:
            pending = PENDING_MFA.get(key)
        if pending:
            pending["code"] = mfa_code.strip()
            pending["code_ready"].set()
            finished = pending["done"].wait(timeout=20)
            with MFA_LOCK:
                err = pending.get("error")
                client = pending.get("client")
                PENDING_MFA.pop(key, None)
            if client:
                return client, None
            return None, err or (
                "Timed out waiting for Garmin MFA verification."
                if not finished
                else "Garmin MFA verification failed."
            )

    state = {
        "mfa_needed": threading.Event(),
        "code_ready": threading.Event(),
        "done": threading.Event(),
        "code": None,
        "client": None,
        "error": None,
    }
    with MFA_LOCK:
        PENDING_MFA[key] = state

    def prompt_mfa_from_ui():
        state["mfa_needed"].set()
        state["code_ready"].wait(timeout=120)
        return (state["code"] or "").strip()

    def run_login():
        try:
            c = Garmin(email, password, prompt_mfa=prompt_mfa_from_ui)
            c.login(TOKENSTORE)
            state["client"] = c
        except Exception as e:
            state["error"] = str(e)
        finally:
            state["done"].set()

    threading.Thread(target=run_login, daemon=True).start()

    if state["done"].wait(timeout=4):
        with MFA_LOCK:
            PENDING_MFA.pop(key, None)
        if state["client"]:
            return state["client"], None
        err = state["error"] or "Garmin login failed."
        return None, f"Garmin login failed: {err}"

    if state["mfa_needed"].wait(timeout=4):
        return (
            None,
            "MFA required: check your email or authenticator app for the 6-digit code, enter it in the box, and click Sync again.",
        )

    return None, "Garmin login failed: timed out waiting for Garmin response."


@app.route("/")
def index():
    return HTML


@app.route("/sync-garmin", methods=["POST"])
def sync_garmin():
    body = request.get_json(force=True)
    email = body.get("email", "").strip()
    password = body.get("password", "")
    mfa_code = (body.get("mfa_code") or "").strip()
    days = max(1, min(90, int(body.get("days", 30))))
    eng.HR_MAX = int(body.get("hr_max", 198))
    eng.HR_REST = int(body.get("hr_rest", 48))
    try:
        races = eng.parse_races(body.get("races"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    client, auth_err = login_garmin(email, password, mfa_code)
    if auth_err:
        is_mfa = "MFA required" in auth_err
        return jsonify({"error": auth_err, "mfa_required": is_mfa}), (428 if is_mfa else 401)

    end_d = date.today()
    start_d = end_d - timedelta(days=days)
    activities = client.get_activities_by_date(start_d.isoformat(), end_d.isoformat(), "running")

    if not activities:
        return jsonify({"error": f"No running activities found in the last {days} days."}), 404

    runs = []
    for act in activities:
        act_id = act["activityId"]
        fit_path = FIT_DIR / f"{act_id}.fit"

        if not fit_path.exists():
            try:
                raw_zip = client.download_activity(act_id, dl_fmt=client.ActivityDownloadFormat.ORIGINAL)
                with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
                    fit_member = next((m for m in zf.namelist() if m.lower().endswith(".fit")), None)
                    if fit_member:
                        fit_path.write_bytes(zf.read(fit_member))
            except Exception:
                continue

        if fit_path.exists():
            act_type = (act.get("activityType", {}).get("typeKey") or "").lower()
            surface = "track" if "track" in act_type else ("trail" if "trail" in act_type else "road")
            res = safe_parse(fit_path, surface, "trainer")
            if res:
                runs.append(res)

    if not runs:
        return jsonify({"error": "Downloaded activities, but none had valid GPS/running data."}), 400

    save_wx_cache()
    return jsonify(build_report(runs, races))


@app.route("/analyze", methods=["POST"])
def analyze():
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "No files uploaded."}), 400

    meta = json.loads(request.form.get("metadata", "{}"))
    eng.HR_MAX = int(request.form.get("hr_max", 198))
    eng.HR_REST = int(request.form.get("hr_rest", 48))
    try:
        races = eng.parse_races(json.loads(request.form.get("races", "[]")))
    except (ValueError, json.JSONDecodeError) as e:
        return jsonify({"error": f"Could not read race entries: {e}"}), 400

    runs = []
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        for f in files:
            fname = f.filename
            lower = fname.lower()
            info = meta.get(fname, {})
            surf = info.get("surface", "road")
            shoe = info.get("shoe", "trainer")

            if lower.endswith(".fit"):
                path = tmp / fname
                f.save(path)
                res = safe_parse(path, surf, shoe)
                if res:
                    runs.append(res)
            elif lower.endswith(".zip"):
                zpath = tmp / fname
                f.save(zpath)
                try:
                    with zipfile.ZipFile(zpath, "r") as zf:
                        for member in zf.namelist():
                            if member.lower().endswith(".fit") and not member.startswith("__MACOSX"):
                                extracted = Path(zf.extract(member, tmp))
                                res = safe_parse(extracted, surf, shoe)
                                if res:
                                    runs.append(res)
                except zipfile.BadZipFile:
                    continue

    if not runs:
        return jsonify({"error": "No valid running data found in uploaded files."}), 400

    save_wx_cache()
    return jsonify(build_report(runs, races))


if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5001)))