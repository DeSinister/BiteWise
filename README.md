# BiteWise

Personalized food analysis for packaged products. Look up items on [Open Food Facts](https://world.openfoodfacts.org), add your allergies and diet in plain language, and get nutrition, health, and environment scores shaped for you.

**Live demo:** [bitewise-min.onrender.com](https://bitewise-min.onrender.com)

## What it does

- **Identify a product:** search by name, enter a barcode, or upload or capture a barcode photo.
- **Describe yourself (optional):** one text box or voice dictation for allergies, diet, meds, and goals.
- **Three paths:** product only, your description only (find products first), or both for full personalization.
- **Verified data:** suggestions and lookups are checked against Open Food Facts; search can rewrite the query when nothing matches.
- **After analyze:** similar products and better goal matches you can open in a new report with one tap.

## Quick start (local)

**Requirements:** Python 3.11+, Java (for barcode decoding via pyzxing), `CLAUDE_API_KEY` from [Anthropic](https://console.anthropic.com/).

```bash
git clone https://github.com/DeSinister/BiteWise.git
cd BiteWise
pip install -r requirements.txt
```

Create a `.env` file in the project root (not committed):

```bash
CLAUDE_API_KEY=your_key_here
SECRET_KEY=any_random_string_for_sessions
```

Run:

```bash
./dev
# or: ./scripts/run-dev.sh
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

## Project layout

| Path | Purpose |
|------|---------|
| `app.py` | Flask app, Open Food Facts helpers, analyze route |
| `prompts/` | Claude prompts for analysis, intake, and product suggestions |
| `templates/` | Jinja UI (home, scan, results) |
| `static/` | Styles and client scripts |
| `scripts/ai_safety_eval.py` | Optional eval harness against a running server |

## Deploy (Render)

Runs with Gunicorn (`Dockerfile`). Set `CLAUDE_API_KEY` and `SECRET_KEY` in the Render dashboard.

**Usage stats survive deploys** when you use a persistent disk (see `render.yaml`):

- Disk mounted at `/var/data`
- `USAGE_STATS_PATH=/var/data/usage_stats.json`

Counters also **floor** at values in `data/usage_stats.baseline.json` (committed), so a fresh container never shows zero after you bump the baseline.

Public JSON: `GET /api/stat` or `/api/stats`

| Field | Meaning |
|-------|---------|
| `unique_visitors` | Browsers with a visitor cookie |
| `completed_analyses` | Full analyze reports |
| `profile_product_finds` | “Find food products” flows that returned hits |
| `off_searches` | Successful Open Food Facts name searches |

After a traffic milestone:

```bash
python3 scripts/bump-stats-baseline.py --url https://bitewise-min.onrender.com/api/stat
git add data/usage_stats.baseline.json && git commit -m "Bump public stats baseline"
```

## Disclaimer

BiteWise is decision support, not medical advice. Confirm allergies and prescriptions with a qualified professional.

## Author

[Nishq Desai](https://github.com/DeSinister) · [Portfolio](https://desinister.github.io)