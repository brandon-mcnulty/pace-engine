# Pace Engine

A local running performance and race-prediction web app that syncs directly with Garmin Connect (with browser MFA support) or analyzes exported `.fit` / `.zip` files.

## What It Does
- **Direct Garmin Connect Sync + Drag-and-Drop Upload:** Pulls recent activities directly via `garminconnect` or processes local `.fit` and `.zip` exports.
- **Environmental Normalization:** Pulls historical hourly temperature, dew point, and elevation data (via Open-Meteo and smoothed altitude profiles) to normalize pace for heat, humidity, grade, and altitude.
- **Optical HR Cadence-Lock Filtering:** Detects and strips segments where wrist heart rate mirrors step cadence before computing HR-based VO2 max and running economy.
- **Race-Anchored VDOT & Tier Breakdowns:** Anchors predictions to recent races using Daniels-Gilbert VDOT curves and generates **S, A, B, C, D, and F** execution tiers for events from the 800m to 10,000m.

## Quick Start (macOS / Linux)

1. **Clone the repository and enter the folder:**
   ```bash
   git clone [https://github.com/brandon-mcnulty/pace-engine.git](https://github.com/brandon-mcnulty/pace-engine.git)
   cd pace-engine
   ```

2. **Create a virtual environment and install dependencies:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. **Start the local web server:**
   ```bash
   python server.py
   ```

4. **Open in your browser:**
   Navigate to `http://127.0.0.1:5001`.
