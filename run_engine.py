#!/usr/bin/env python3
"""
run_engine.py v2.1

Parses Garmin/COROS .fit files and estimates fitness + race times,
including S/A/B/C/D/F tier breakdowns per predicted race event.
"""
import argparse
import json
import math
import statistics
from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta, timezone
from pathlib import Path

# --- ATHLETE PROFILE ---
HR_MAX = 198
HR_REST = 48
ACCLIMATIZED_TO_ALTITUDE = True  # set False if traveling to altitude <3 weeks
TRAIN_HALF_LIFE_DAYS = 28.0      # recency weighting for training-file bests
RACE_HALF_LIFE_DAYS = 60.0       # recency weighting for race anchors
THRESHOLD_FRACTION = 0.88        # threshold pace = speed at 88% of VDOT (Daniels T-pace)

# --- ENVIRONMENT MULTIPLIERS (speed multipliers; heuristics -- calibrate to your own races) ---
SURFACE_MOD = {"track": 0.995, "road": 1.000, "cinder": 1.018, "trail": 1.030, "grass": 1.040}
SHOE_MOD = {"trainer": 1.000, "tempo": 0.992, "supershoe": 0.979, "spikes": 0.980}

# Baseline (road + daily trainer) -> race day (track + super spikes), applied to TIME
RACE_DAY_BOOST = {800: 0.975, 1500: 0.975, 1609.34: 0.975, 3000: 0.976, 5000: 0.976, 10000: 0.978}
EVENTS = [(800, "800m"), (1500, "1500m"), (1609.34, "Mile"), (3000, "3000m"),
          (5000, "5000m"), (10000, "10,000m")]

TIER_SPECS = [
    ("S", "Peak / Breakthrough", 0.985, "All-out execution, ideal conditions, best-case kick"),
    ("A", "Target Race", 1.000, "Baseline projection met with sharp pacing"),
    ("B", "Solid / Controlled", 1.015, "Steady effort slightly shy of peak projection"),
    ("C", "Conservative / Off-Peak", 1.035, "Suboptimal conditions, conservative start, or flat finish"),
    ("D", "Rough Day", 1.060, "Heavy legs, heat/wind tax, or tactical misstep"),
    ("F", "Blowup / Setback", 1.090, "Slower than D tier — early burn or major fatigue"),
]

WINDOWS = [10, 60, 120, 180, 300, 720, 1200]
HARD_HRR = {180: 0.88, 300: 0.88, 720: 0.86, 1200: 0.82}  # mean %HRR that counts as a hard effort
SEMICIRCLE_TO_DEG = 180.0 / (2 ** 31)


# ----------------------------------------------------------------------------
# Physiology helpers
# ----------------------------------------------------------------------------
def vo2_cost(v_m_min):
    """Daniels-Gilbert oxygen cost of running (ml/kg/min), v in m/min."""
    return -4.60 + 0.182258 * v_m_min + 0.000104 * v_m_min ** 2


def speed_for_vo2(vo2):
    """Inverse of vo2_cost -> m/min."""
    a, b, c = 0.000104, 0.182258, -(vo2 + 4.60)
    return (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a)


def pct_vo2max(t_min):
    """Fraction of VO2max sustainable for t minutes (Daniels-Gilbert)."""
    return 0.8 + 0.1894393 * math.exp(-0.012778 * t_min) + 0.2989558 * math.exp(-0.1932605 * t_min)


def vdot(dist_m, time_s):
    t = time_s / 60.0
    return vo2_cost(dist_m / t) / pct_vo2max(t)


def time_for_vdot(vd, dist_m):
    lo, hi = dist_m / 12.0, dist_m / 1.5  # seconds
    for _ in range(80):
        mid = (lo + hi) / 2
        if vdot(dist_m, mid) > vd:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def minetti_grade_multiplier(grade):
    """Minetti et al. (2002) cost of running, normalized to flat (3.6 J/kg/m)."""
    i = max(-0.30, min(0.30, grade))
    c_r = 155.4 * i ** 5 - 30.4 * i ** 4 - 43.3 * i ** 3 + 46.3 * i ** 2 + 19.5 * i + 3.6
    return max(0.75, c_r / 3.6)


def heat_multiplier(temp_f, dew_f, is_interval=False):
    """Temp + dew point (F) pace adjustment. Rule-of-thumb curve (Hadley-style), not a lab model."""
    combined = temp_f + dew_f
    if combined <= 100.0:
        return 1.0
    x = (combined - 100.0) / 10.0
    pct = min(0.10, 0.002 * x + 0.0012 * x ** 2)
    if is_interval:
        pct *= 0.5
    return 1.0 + pct


def altitude_factor(alt_m, acclimatized=ACCLIMATIZED_TO_ALTITUDE):
    if alt_m is None or alt_m <= 500.0:
        return 1.0
    rate = 0.022 if acclimatized else 0.034
    return 1.0 + min(0.12, ((alt_m - 500.0) / 1000.0) * rate)


# ----------------------------------------------------------------------------
# Grade (smoothed)
# ----------------------------------------------------------------------------
def _moving_avg(vals, k):
    ps = [0.0]
    for v in vals:
        ps.append(ps[-1] + v)
    n = len(vals)
    out = []
    for i in range(n):
        lo, hi = max(0, i - k), min(n - 1, i + k)
        out.append((ps[hi + 1] - ps[lo]) / (hi - lo + 1))
    return out


def grade_multipliers(dist, alt, half_span=25.0, min_span=30.0, max_grade=0.15):
    """Per-sample Minetti multiplier from smoothed altitude over >= min_span meters of distance."""
    n = len(dist)
    if n == 0 or all(a is None for a in alt):
        return [1.0] * n
    first = next(a for a in alt if a is not None)
    filled, last = [], first
    for a in alt:
        last = a if a is not None else last
        filled.append(last)
    sm = _moving_avg(filled, 5)
    out = []
    for i in range(n):
        lo = bisect_left(dist, dist[i] - half_span)
        hi = min(n - 1, bisect_right(dist, dist[i] + half_span) - 1)
        span = dist[hi] - dist[lo]
        if span < min_span:
            out.append(1.0)
            continue
        g = max(-max_grade, min(max_grade, (sm[hi] - sm[lo]) / span))
        out.append(minetti_grade_multiplier(g))
    return out


# ----------------------------------------------------------------------------
# Weather (cached, averaged over the run)
# ----------------------------------------------------------------------------
def fetch_weather(lat, lon, start, end, cache):
    """Mean (temp_F, dew_F) over the hours the run spans. Cached; archive API then forecast API."""
    if lat is None or lon is None or start is None or end is None:
        return None
    key = f"{lat:.2f},{lon:.2f},{start:%Y-%m-%dT%H}"
    if key in cache:
        return tuple(cache[key])
    try:
        import requests
    except ImportError:
        return None
    wanted = set()
    h = start.replace(minute=0, second=0, microsecond=0)
    while h <= end:
        wanted.add(f"{h:%Y-%m-%dT%H}:00")
        h += timedelta(hours=1)
    for base in ("https://archive-api.open-meteo.com/v1/archive", "https://api.open-meteo.com/v1/forecast"):
        try:
            r = requests.get(base, timeout=8, params={
                "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
                "start_date": start.strftime("%Y-%m-%d"), "end_date": end.strftime("%Y-%m-%d"),
                "hourly": "temperature_2m,dew_point_2m", "temperature_unit": "fahrenheit",
                "timezone": "GMT"})
            if r.status_code != 200:
                continue
            hr = r.json().get("hourly", {})
            temps, dews = [], []
            for t, tf, df in zip(hr.get("time", []), hr.get("temperature_2m", []), hr.get("dew_point_2m", [])):
                if t in wanted and tf is not None and df is not None:
                    temps.append(tf)
                    dews.append(df)
            if temps:
                res = (statistics.mean(temps), statistics.mean(dews))
                cache[key] = list(res)
                return res
        except Exception:
            continue
    return None


# ----------------------------------------------------------------------------
# Per-run analysis
# ----------------------------------------------------------------------------
def _first(r, *keys):
    for k in keys:
        if r.get(k) is not None:
            return r[k]
    return None


def best_windows(points, windows, max_gap=5.0):
    """Best average normalized speed per window length, plus mean %HRR during that best window."""
    segs, cur = [], [points[0]]
    for a, b in zip(points, points[1:]):
        if b["t"] - a["t"] > max_gap or b["t"] - a["t"] <= 0:
            segs.append(cur)
            cur = [b]
        else:
            cur.append(b)
    segs.append(cur)

    best = {w: {"v": 0.0, "hrr": None} for w in windows}
    for seg in segs:
        n = len(seg)
        if n < 2 or seg[-1]["t"] - seg[0]["t"] < min(windows) * 0.97:
            continue
        t = [p["t"] for p in seg]
        cd_an, cd_ae, ch, cht = [0.0], [0.0], [0.0], [0.0]
        for i in range(1, n):
            dt = t[i] - t[i - 1]
            cd_an.append(cd_an[-1] + seg[i]["norm_an"] * dt)
            cd_ae.append(cd_ae[-1] + seg[i]["norm_ae"] * dt)
            hr = seg[i]["hr"]
            ch.append(ch[-1] + (hr * dt if hr else 0.0))
            cht.append(cht[-1] + (dt if hr else 0.0))
        for w in windows:
            cd = cd_an if w < 120 else cd_ae
            for r in range(1, n):
                l = bisect_left(t, t[r] - w)
                el = t[r] - t[l]
                if el < 0.97 * w:
                    continue
                v = (cd[r] - cd[l]) / el
                if v > best[w]["v"]:
                    hrt = cht[r] - cht[l]
                    hrr = ((ch[r] - ch[l]) / hrt - HR_REST) / (HR_MAX - HR_REST) if hrt > 0.8 * el else None
                    best[w] = {"v": v, "hrr": hrr}
    return best


def analyze_records(records, name, surface="road", shoe="trainer", weather=None):
    """Core per-run analysis on decoded FIT 'record' dicts. `weather` = (temp_F, dew_F) or None."""
    if len(records) < 30:
        return None
    first_ts = next((r["timestamp"] for r in records if r.get("timestamp")), None)
    if first_ts is None:
        return None

    pts, prev_ts, prev_speed, pauses = [], None, None, 0
    for r in records:
        ts = r.get("timestamp")
        speed = _first(r, "enhanced_speed", "speed")
        if ts is None or speed is None or speed < 1.2:
            if prev_ts is not None and ts is not None and (ts - prev_ts).total_seconds() > 15:
                pauses += 1
            prev_ts = ts if ts is not None else prev_ts
            continue
        if speed > 10.5:
            continue
        if prev_speed is not None and prev_ts is not None:
            dt = (ts - prev_ts).total_seconds()
            if 0 < dt <= 2 and abs(speed - prev_speed) > 3.5:
                continue
        hr = r.get("heart_rate")
        hr = hr if hr and 40 <= hr <= 230 else None
        raw_cad = r.get("cadence")
        frac = r.get("fractional_cadence", 0.0) or 0.0
        spm = None
        if raw_cad is not None:
            spm = (raw_cad + frac) * 2.0 if raw_cad < 130 else (raw_cad + frac)
        pts.append({"t": (ts - first_ts).total_seconds(), "speed": speed,
                    "alt": _first(r, "enhanced_altitude", "altitude"),
                    "hr": hr, "spm": spm, "gct": r.get("stance_time")})
        prev_ts, prev_speed = ts, speed
    if len(pts) < 30:
        return None
    n = len(pts)

    dist = [0.0]
    for i in range(1, n):
        dist.append(dist[-1] + pts[i]["speed"] * max(0.0, min(pts[i]["t"] - pts[i - 1]["t"], 5.0)))
    gm = [1.0] * n if surface == "track" else grade_multipliers(dist, [p["alt"] for p in pts])

    is_interval = pauses >= 3 or surface == "track"
    heat = heat_multiplier(*weather, is_interval=is_interval) if weather else 1.0
    base_env = heat * SURFACE_MOD.get(surface, 1.0) * SHOE_MOD.get(shoe, 1.0)
    for p, g in zip(pts, gm):
        p["metab"] = p["speed"] * g
        p["norm_an"] = p["metab"] * base_env
        p["norm_ae"] = p["norm_an"] * altitude_factor(p["alt"])

    streak, locked = 0, set()
    for i, p in enumerate(pts):
        if p["hr"] and p["spm"] and abs(p["hr"] - p["spm"]) <= 3.5:
            streak += 1
        else:
            if streak >= 45:
                locked.update(range(i - streak, i))
            streak = 0
    if streak >= 45:
        locked.update(range(n - streak, n))
    for i in locked:
        pts[i]["hr"] = None

    best = best_windows(pts, WINDOWS)

    vo2_samples, ef_samples = [], []
    for i in range(60, n):
        p = pts[i]
        if p["hr"] is None or p["t"] < 300:
            continue
        if abs(p["metab"] - pts[i - 30]["metab"]) > 0.6:
            continue
        hrr = (p["hr"] - HR_REST) / (HR_MAX - HR_REST)
        v = p["metab"] * 60.0
        if 0.70 <= hrr <= 0.95:
            vo2_samples.append(3.5 + (vo2_cost(v) - 3.5) / hrr)
        if 0.70 <= hrr <= 0.85:
            ef_samples.append(v / p["hr"])
    hot = heat > 1.02
    vo2_run = statistics.median(vo2_samples) if len(vo2_samples) >= 120 and not hot else None

    band = [p for p in pts if 4.0 <= p["speed"] <= 5.2]
    gct_band = [p["gct"] for p in band if p["gct"] and 130 < p["gct"] < 320]
    hrs = sorted(p["hr"] for p in pts if p["hr"])
    total_km = sum(pts[i]["speed"] * (pts[i]["t"] - pts[i - 1]["t"]) for i in range(1, n)
                   if 0 < pts[i]["t"] - pts[i - 1]["t"] <= 5.0) / 1000.0

    return {
        "name": name, "date": first_ts, "surface": surface, "shoe": shoe,
        "weather": weather, "heat_mult": heat, "hot": hot, "is_interval": is_interval,
        "lock_pct": 100.0 * len(locked) / n, "best": best, "vo2_run": vo2_run,
        "ef_median": statistics.median(ef_samples) if len(ef_samples) >= 60 else None,
        "gct_band": statistics.median(gct_band) if len(gct_band) >= 60 else None,
        "hr_p995": hrs[int(0.995 * (len(hrs) - 1))] if len(hrs) > 60 else None,
        "total_km": total_km,
    }


def parse_fit_file(filepath, surface="road", shoe="trainer", weather_cache=None):
    from garmin_fit_sdk import Decoder, Stream
    weather_cache = {} if weather_cache is None else weather_cache
    messages, _ = Decoder(Stream.from_file(str(filepath))).read()
    records = messages.get("record_mesgs", [])
    ts = [r["timestamp"] for r in records if r.get("timestamp")]
    lat = next((r["position_lat"] * SEMICIRCLE_TO_DEG for r in records if r.get("position_lat") is not None), None)
    lon = next((r["position_long"] * SEMICIRCLE_TO_DEG for r in records if r.get("position_long") is not None), None)
    weather = fetch_weather(lat, lon, ts[0], ts[-1], weather_cache) if ts else None
    return analyze_records(records, filepath.name, surface, shoe, weather)


# ----------------------------------------------------------------------------
# Races & Tiers
# ----------------------------------------------------------------------------
def _parse_time(x):
    if isinstance(x, (int, float)):
        return float(x)
    secs = 0.0
    for part in str(x).split(":"):
        secs = secs * 60 + float(part)
    return secs


def parse_races(items):
    """Validate/convert a list of race dicts (from races.json or the web UI). Raises ValueError on bad rows."""
    races = []
    for r in items or []:
        try:
            races.append({
                "name": r.get("name", ""),
                "date": datetime.strptime(r["date"], "%Y-%m-%d").replace(tzinfo=timezone.utc),
                "distance_m": float(r["distance_m"]), "time_s": _parse_time(r["time"]),
                "surface": r.get("surface", "road"), "shoe": r.get("shoe", "trainer"),
                "weight": float(r.get("weight", 1.0)),
            })
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"Bad race entry {r!r}: {e}")
    return races


def load_races(path):
    if not path or not Path(path).exists():
        return []
    return parse_races(json.loads(Path(path).read_text()))


def build_tiers(dist_m, baseline_time_s):
    """Build S, A, B, C, D, F tier targets from baseline predicted time `baseline_time_s`."""
    tiers = []
    for grade, label, mult, desc in TIER_SPECS:
        t_tier = baseline_time_s * mult
        prefix = ">" if grade == "F" else ""
        suffix = "+" if grade == "F" else ""
        tiers.append({
            "tier": grade,
            "label": label,
            "time_s": t_tier,
            "time": f"{prefix}{fmt_time(t_tier)}{suffix}",
            "pace": f"{prefix}{fmt_pace_mi(dist_m / t_tier)}{suffix}",
            "delta_pct": round((mult - 1.0) * 100.0, 1),
            "note": desc,
        })
    return tiers


# ----------------------------------------------------------------------------
# Formatting
# ----------------------------------------------------------------------------
def fmt_time(seconds):
    mins = int(seconds // 60)
    secs = seconds - mins * 60
    return f"{mins}:{secs:05.2f}" if seconds < 360 else f"{mins}:{secs:04.1f}"


def fmt_pace_mi(speed_ms):
    s = round(1609.344 / speed_ms)
    return f"{s // 60}:{s % 60:02d}/mi"


# ----------------------------------------------------------------------------
# Aggregation / report
# ----------------------------------------------------------------------------
def build_report(runs, races, now=None):
    now = now or max((r["date"] for r in runs), default=datetime.now(timezone.utc))
    warnings = []

    wb = {w: {"v": 0.0, "hrr": None, "run": None} for w in WINDOWS}
    for r in runs:
        age = max(0.0, (now - r["date"]).total_seconds() / 86400.0)
        mult = 1.0 - (1.0 - 0.5 ** (age / TRAIN_HALF_LIFE_DAYS)) * 0.04
        for w, b in r["best"].items():
            if b["v"] * mult > wb[w]["v"]:
                wb[w] = {"v": b["v"] * mult, "hrr": b["hrr"], "run": r["name"]}

    pts = [(w, wb[w]["v"] * w) for w in (120, 180, 300, 720, 1200) if wb[w]["v"] > 2.5]
    cs = d_prime = r2 = None
    if len(pts) >= 3:
        tm = statistics.mean(p[0] for p in pts)
        dm = statistics.mean(p[1] for p in pts)
        sxx = sum((t - tm) ** 2 for t, _ in pts)
        cs = max(2.5, sum((t - tm) * (d - dm) for t, d in pts) / sxx)
        d_prime = max(60.0, min(350.0, dm - cs * tm))
        ss_res = sum((d - (d_prime + cs * t)) ** 2 for t, d in pts)
        ss_tot = sum((d - dm) ** 2 for _, d in pts)
        r2 = 1 - ss_res / ss_tot if ss_tot > 0 else None

    floors = [vdot(wb[w]["v"] * w, w) for w in (180, 300, 720, 1200) if wb[w]["v"] > 2.5]
    train_vdot = max(floors) if floors else None

    race_rows = []
    for rc in races:
        mod = SURFACE_MOD.get(rc["surface"], 1.0) * SHOE_MOD.get(rc["shoe"], 1.0)
        age = max(0.0, (now - rc["date"]).total_seconds() / 86400.0)
        race_rows.append({"name": rc["name"], "dist": rc["distance_m"], "age": age,
                          "vdot": vdot(rc["distance_m"], rc["time_s"] / mod),
                          "w": rc["weight"] * 0.5 ** (age / RACE_HALF_LIFE_DAYS)})
    wsum = sum(x["w"] for x in race_rows)
    race_vdot = sum(x["vdot"] * x["w"] for x in race_rows) / wsum if wsum >= 0.1 else None
    if races and race_vdot is None:
        warnings.append("All races in races.json are too old to anchor on; add a recent race.")

    if race_vdot is not None:
        fit, basis = race_vdot, "race-anchored"
        if train_vdot and train_vdot > race_vdot:
            fit, basis = min(train_vdot, race_vdot + 2.0), "race-anchored + training trend"
    elif train_vdot:
        fit, basis = train_vdot, "TRAINING-ONLY (lower bound)"
        warnings.append("No race results provided: predictions come from training files and are conservative. "
                        "Continuous all-out 3-20 min efforts rarely appear in interval training.")
    else:
        fit, basis = None, "none"

    vo2s = [r["vo2_run"] for r in runs if r["vo2_run"]]
    vo2_hr = statistics.median(vo2s) if len(vo2s) >= 3 else None
    if vo2_hr and fit and abs(vo2_hr / fit - 1) > 0.15:
        warnings.append(f"HR-based VO2max ({vo2_hr:.1f}) is >15% from performance VDOT ({fit:.1f}). "
                        "Check HR_MAX/HR_REST and optical-HR quality before trusting either number.")
    hr_peaks = [r["hr_p995"] for r in runs if r["hr_p995"]]
    if hr_peaks and max(hr_peaks) > HR_MAX:
        warnings.append(f"Observed HR up to {max(hr_peaks)} exceeds HR_MAX={HR_MAX}: HR_MAX is probably too low, "
                        "which inflates the HR-based VO2max.")
    no_wx = sum(1 for r in runs if r["weather"] is None)
    if no_wx:
        warnings.append(f"Weather missing for {no_wx}/{len(runs)} runs (no heat adjustment applied to them).")

    efs = [r["ef_median"] for r in runs if r["ef_median"]]
    econ = min(100, max(40, int(75 + (statistics.median(efs) - 1.55) * 50))) if efs else None
    gcts = [r["gct_band"] for r in runs if r["gct_band"]]
    stiff = min(100, max(40, int(75 + (215 - statistics.median(gcts)) * 0.5))) if gcts else None

    lt_speed = speed_for_vo2(THRESHOLD_FRACTION * fit) / 60.0 if fit else None

    def hard(w):
        return wb[w]["hrr"] is not None and wb[w]["hrr"] >= HARD_HRR[w]

    preds = []
    for dist, label in EVENTS:
        if not fit:
            continue
        t = time_for_vdot(fit, dist) * RACE_DAY_BOOST[dist]
        recent = [x for x in race_rows if x["age"] <= 75 and x["w"] > 0.3]
        near = min(recent, key=lambda x: abs(math.log(x["dist"] / dist)), default=None)
        ratio = near["dist"] / dist if near else None
        if dist < 1000:
            conf, note = "LOW", "VDOT undershoots 800m speed; treat as an upper bound on time"
        elif near and 0.5 <= ratio <= 2.0:
            conf, note = "HIGH", f"anchored on {near['name'] or 'recent race'} ({near['dist'] / 1000:.1f}k, {near['age']:.0f}d ago)"
        elif near and 0.2 <= ratio <= 6.0:
            conf, note = "MEDIUM", f"extrapolated from {near['name'] or 'recent race'} ({near['dist'] / 1000:.1f}k)"
        elif hard(300) and hard(720):
            conf, note = "MEDIUM", "training-only; 5 and 12 min bests were hard efforts"
        else:
            conf, note = "LOW", "training-only; best efforts were sub-max, so this is conservative"
        preds.append({
            "event": label,
            "dist_m": dist,
            "time_s": t,
            "time": fmt_time(t),
            "pace": fmt_pace_mi(dist / t),
            "confidence": conf,
            "note": note,
            "tiers": build_tiers(dist, t),
        })

    return {
        "runs_analyzed": len(runs), "total_km": sum(r["total_km"] for r in runs),
        "fitness_basis": basis, "vdot": fit, "race_vdot": race_vdot, "training_vdot_floor": train_vdot,
        "vo2max_hr_based": vo2_hr, "vo2_runs_used": len(vo2s),
        "threshold_pace": fmt_pace_mi(lt_speed) if lt_speed else None,
        "critical_speed_pace": fmt_pace_mi(cs) if cs else None, "d_prime_m": d_prime, "cs_r2": r2,
        "economy_index": econ, "stiffness_index": stiff,
        "hr_lock_pct": statistics.mean(r["lock_pct"] for r in runs),
        "predictions": preds, "warnings": warnings,
    }


def print_report(rep):
    print(f"\n=== PERFORMANCE ENGINE REPORT ({rep['runs_analyzed']} runs, {rep['total_km']:.0f} km) ===")
    if rep["vdot"]:
        extra = ""
        if rep["race_vdot"]:
            extra = f" | races {rep['race_vdot']:.1f}"
        if rep["training_vdot_floor"]:
            extra += f" | training floor {rep['training_vdot_floor']:.1f}"
        print(f"Performance VDOT (VO2max-equiv) : {rep['vdot']:.1f}  [{rep['fitness_basis']}{extra}]")
    if rep["vo2max_hr_based"]:
        print(f"HR-based VO2max (median)        : {rep['vo2max_hr_based']:.1f}  ({rep['vo2_runs_used']} steady runs)")
    else:
        print("HR-based VO2max                 : n/a (need >=3 steady, non-hot runs with clean HR)")
    if rep["threshold_pace"]:
        print(f"Threshold pace (88% VDOT)       : {rep['threshold_pace']}")
    if rep["critical_speed_pace"]:
        r2 = f", R2 {rep['cs_r2']:.2f}" if rep["cs_r2"] is not None else ""
        print(f"Training CS (lower bound)       : {rep['critical_speed_pace']} (D' {rep['d_prime_m']:.0f}m{r2})")
    print(f"Economy index (HR-banded EF)    : {rep['economy_index']}/100" if rep["economy_index"] else "Economy index                  : n/a")
    print(f"Stiffness index (GCT @ ~6:00/mi): {rep['stiffness_index']}/100" if rep["stiffness_index"] else "Stiffness index                 : n/a (no GCT in band)")
    print(f"Sensor audit                    : {rep['hr_lock_pct']:.1f}% of HR filtered for cadence lock")
    print("\n--- RACE PREDICTIONS (track + spikes) ---")
    for p in rep["predictions"]:
        print(f"{p['event']:<8} | {p['time']:<9} | {p['pace']:<9} | {p['confidence']:<6} | {p['note']}")
    for w in rep["warnings"]:
        print(f"! {w}")


def analyze_folder(folder_path, races_path=None, json_out=None, quiet=False):
    folder = Path(folder_path)
    meta_file = folder / "metadata.json"
    meta = json.loads(meta_file.read_text()) if meta_file.exists() else {}
    cache_file = folder / "weather_cache.json"
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}

    fit_files = sorted(folder.glob("*.fit"))
    if not fit_files:
        print(f"No .fit files found in {folder}. Drop your Garmin/COROS .fit files there and re-run.")
        return None
    runs, unlabeled = [], 0
    for f in fit_files:
        info = meta.get(f.name)
        if info is None:
            unlabeled += 1
            info = {}
        try:
            res = parse_fit_file(f, info.get("surface", "road"), info.get("shoe", "trainer"), cache)
        except Exception as e:
            print(f"  skipped {f.name}: {e}")
            continue
        if res:
            runs.append(res)
    cache_file.write_text(json.dumps(cache))
    if not runs:
        print("No valid running data parsed.")
        return None

    rep = build_report(runs, load_races(races_path))
    if unlabeled:
        rep["warnings"].append(f"{unlabeled} file(s) have no entry in metadata.json (assumed road + trainer). "
                               "Unlabeled spikes/supershoe/grass runs skew every normalization.")
    if not quiet:
        print_report(rep)
    if json_out:
        Path(json_out).write_text(json.dumps(rep, indent=2, default=str))
    return rep


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", nargs="?", default="./fit_files")
    ap.add_argument("--races", default="races.json")
    ap.add_argument("--json", dest="json_out")
    a = ap.parse_args()
    analyze_folder(a.folder, a.races, a.json_out)