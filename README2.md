# Pace Engine — Mathematical Model & Pipeline Architecture

Pace Engine transforms raw GPS/heart-rate telemetry (`.fit` files) and recent race marks into normalized fitness metrics and execution-tiered race projections. Each activity runs through a sequential normalization stack before anchoring predictions to Daniels-Gilbert VDOT curves.

---

## How the Pipeline Stacks

[1] Raw .FIT Telemetry (Speed, Altitude, HR, Cadence, GCT)
         │
         ▼
[2] Signal Hygiene & Cadence-Lock Filtering
    └─ Strips optical HR segments where HR mirrors step cadence
         │
         ▼
[3] Environmental & Mechanical Pace Normalization
    ├─ Grade Adjustment (GAP) ──► Smooths elevation noise, normalizes uphill/downhill cost
    ├─ Thermal / Dew Point   ──► Adjusts pace for heat + humidity load (Open-Meteo hourly)
    ├─ Altitude Correction    ──► Adjusts aerobic oxygen penalty above sea level
    └─ Surface & Footwear     ──► Normalizes track/road/trail & super-shoe/spike efficiency
         │
         ▼
[4] Physiological Modeling (Steady-State Segments)
    ├─ Heart Rate Reserve (%HRR)
    ├─ HR-Derived VO2max Estimate
    └─ Running Economy & Stride Stiffness (Normalized Speed vs. %HRR & GCT)
         │
         ▼
[5] Race-Anchored VDOT & S–F Execution Tiers
    ├─ Daniels-Gilbert Oxygen Cost & %VO2max Duration Curves
    └─ Blends race anchor with normalized training trend ──► S, A, B, C, D, F targets
