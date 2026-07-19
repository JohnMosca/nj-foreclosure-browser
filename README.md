# NJ Foreclosure Browser

Local map and table for New Jersey sheriff-sale listings. It scrapes CivilView, enriches addresses with Google Maps and NJGIN parcel data, and serves a single-page browser with filters, favorites, CSV export, Street View, and optional Gemini analysis.

> Research aid only—not legal, investment, title, or appraisal advice. Verify every listing with the sheriff, county clerk, tax office, and a qualified professional before bidding.

## Run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Add keys to .env, then load them into this shell:
set -a; source .env; set +a
python3 server.py
```

Open <http://127.0.0.1:8080>. The checked-in `data.json` is a snapshot; refresh it with `python3 scraper.py`.

## Keys

- `GOOGLE_API_KEY` (required for maps/geocoding): enable Maps JavaScript API, Geocoding API, Street View Static API, and Places API. Restrict the key in Google Cloud by API and, for local use, HTTP referrer/IP as appropriate. Maps JavaScript necessarily receives this key in the browser.
- `GEMINI_API_KEY` (optional): enables the AI Advisor. It stays behind the local Python server.
- `GEMINI_MODEL` (optional): defaults to `gemini-2.5-flash`.

No keys belong in source files or Git. `.env` is ignored.

## Files

- `server.py` — local static server and API proxies
- `scraper.py` — CivilView scraper plus Google/NJGIN enrichment
- `index.html` — dependency-free frontend
- `data.json` — generated listing snapshot

Scraping all counties can take 15–20 minutes and may use billable Google APIs. CivilView and county data can change or be incomplete.
