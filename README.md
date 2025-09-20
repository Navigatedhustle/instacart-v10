# Grocery-in-a-Click + Instacart Linker (ActivBlaze)

A production-ready MVP for busy professionals, focused on high-protein, low-effort weekly planning with Instacart deep links.

## Tech
- Flask + Jinja + vanilla JS
- Tailwind CDN, dark mode, premium UI
- No heavy deps; print-to-PDF via browser print dialog
- Lightweight telemetry to `telemetry.jsonl` (can disable in `config.py`)

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export FLASK_APP=app.py && flask run  # Windows PowerShell: $env:FLASK_APP="app.py"; flask run
```

## Deploy to Render
1. Create new Web Service.
2. Build command: `pip install -r requirements.txt`
3. Start command: `gunicorn -w 2 -b 0.0.0.0:${PORT} app:app` (Render auto adds gunicorn if needed)
4. Add environment (optional): `PYTHONUNBUFFERED=1`.
5. Add a persistent disk only if you want telemetry persistence.

## Deploy to Railway
1. Create a new Python service.
2. Add `requirements.txt`.
3. Start command: `python app.py` (or `gunicorn app:app` if using Gunicorn plugin).
4. Expose the port that Flask prints (defaults to 5000); Railway maps it automatically.

## GHL Embed (full width, responsive height)
Paste this in your GHL custom HTML element:
```html
<div style="width:100%;max-width:100%;margin:0 auto;">
  <iframe
    src="YOUR_RENDER_OR_RAILWAY_URL"
    width="100%"
    height="1600"
    style="border:0;width:100%;min-height:1600px;"
    loading="lazy"
    referrerpolicy="no-referrer-when-downgrade"
    allow="clipboard-write"
  ></iframe>
</div>
```

## Customize
- `config.py`: app name, accent color, logo, terms URL, affiliate tags, telemetry toggle
- `data/catalog.json`: items and recipes; add store variants by duplicating entries with different tags
