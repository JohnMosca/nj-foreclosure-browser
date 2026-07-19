#!/usr/bin/env python3
"""
Local server for the Foreclosure Browser.
Serves static files, proxies CivilView detail pages, and proxies
Google Maps API requests (Places, Street View) to avoid exposing the API key.

Usage:
    python3 server.py [--port 8080]

Environment variables:
    GOOGLE_API_KEY  — Google Maps API key
    GEMINI_API_KEY  — Optional Gemini API key for AI analysis
"""

import argparse
import json
import os
import re
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://salesweb.civilview.com"
SEARCH_URL = f"{BASE_URL}/Sales/SalesSearch"

GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
MAX_REQUEST_BYTES = 100_000

COUNTY_IDS = {
    "Atlantic": 25,
    "Bergen": 7,
    "Burlington": 3,
    "Camden": 1,
    "Cape May": 52,
    "Cumberland": 6,
    "Essex": 2,
    "Gloucester": 19,
    "Hudson": 10,
    "Hunterdon": 32,
    "Middlesex": 73,
    "Monmouth": 8,
    "Morris": 9,
    "Ocean": 85,
    "Passaic": 17,
    "Salem": 20,
    "Union": 15,
}

# Cache: county -> { session, sheriff_to_pid, timestamp }
_county_cache = {}
CACHE_TTL = 600  # 10 minutes
_cache_lock = threading.Lock()

STATIC_DIR = os.path.dirname(os.path.abspath(__file__))


def _build_county_session(county_name):
    """Load the search page for a county, building a session and sheriff->PropertyId map."""
    county_id = COUNTY_IDS.get(county_name)
    if county_id is None:
        return None, {}

    s = requests.Session()
    s.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
    })

    r = s.get(f"{SEARCH_URL}?countyId={county_id}", timeout=15)
    r.raise_for_status()

    soup = BeautifulSoup(r.text, "html.parser")
    table = soup.find("table", class_="table")
    sheriff_to_pid = {}

    if table:
        # Dynamic column detection — find the sheriff # column
        rows = table.find_all("tr")
        sheriff_col = 1  # default fallback
        if rows:
            headers = rows[0].find_all(["th", "td"])
            for idx, th in enumerate(headers):
                if "SHERIFF" in th.get_text(strip=True).upper():
                    sheriff_col = idx
                    break

        for row in rows[1:]:
            cells = row.find_all("td")
            if len(cells) <= sheriff_col:
                continue
            sheriff = cells[sheriff_col].get_text(strip=True)
            link = row.find("a", href=True)
            if link:
                m = re.search(r"PropertyId=(\d+)", link["href"])
                if m:
                    sheriff_to_pid[sheriff] = m.group(1)

    s.headers["Referer"] = f"{SEARCH_URL}?countyId={county_id}"
    return s, sheriff_to_pid


def get_county_session(county_name):
    """Get or refresh a cached session for a county."""
    with _cache_lock:
        cached = _county_cache.get(county_name)
        if cached and time.time() - cached["timestamp"] < CACHE_TTL:
            return cached["session"], cached["sheriff_to_pid"]

    session, sheriff_to_pid = _build_county_session(county_name)

    with _cache_lock:
        _county_cache[county_name] = {
            "session": session,
            "sheriff_to_pid": sheriff_to_pid,
            "timestamp": time.time(),
        }

    return session, sheriff_to_pid


class ProxyHandler(SimpleHTTPRequestHandler):
    """Serves static files + proxies /detail, /api/places, /api/streetview."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=STATIC_DIR, **kwargs)

    def do_GET(self):
        parsed = urlparse(self.path)

        if parsed.path == "/detail":
            self._handle_detail(parsed)
        elif parsed.path == "/api/places":
            self._handle_places(parsed)
        elif parsed.path == "/api/streetview":
            self._handle_streetview(parsed)
        elif parsed.path == "/api/config":
            self._handle_config()
        else:
            super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/analyze":
            self._handle_analyze()
        else:
            self.send_error(404, "Not found")

    def _handle_config(self):
        """Return the Google API key for frontend use."""
        data = json.dumps({
            "googleApiKey": GOOGLE_API_KEY,
            "geminiEnabled": bool(GEMINI_API_KEY),
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def _handle_analyze(self):
        """Proxy a Gemini request so the optional key never reaches the browser."""
        if not GEMINI_API_KEY:
            self._json_response({"error": "Gemini is not configured"}, 503)
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json_response({"error": "Invalid Content-Length"}, 400)
            return

        if content_length <= 0 or content_length > MAX_REQUEST_BYTES:
            self._json_response({"error": "Invalid request size"}, 400)
            return

        try:
            payload = json.loads(self.rfile.read(content_length))
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{GEMINI_MODEL}:generateContent"
            )
            response = requests.post(
                url,
                params={"key": GEMINI_API_KEY},
                json=payload,
                timeout=90,
            )
            if not response.ok:
                self._json_response({"error": f"Gemini API error {response.status_code}"}, 502)
                return
            self._json_response(response.json())
        except (json.JSONDecodeError, TypeError):
            self._json_response({"error": "Invalid JSON body"}, 400)
        except requests.RequestException:
            self._json_response({"error": "Gemini request failed"}, 502)

    def _handle_detail(self, parsed):
        params = parse_qs(parsed.query)
        county = params.get("county", [None])[0]
        sheriff = params.get("sheriff", [None])[0]

        if not county or not sheriff:
            self.send_error(400, "Missing county or sheriff parameter")
            return

        try:
            session, sheriff_to_pid = get_county_session(county)
            if session is None:
                self.send_error(400, f"Unknown county: {county}")
                return

            pid = sheriff_to_pid.get(sheriff)
            if not pid:
                with _cache_lock:
                    _county_cache.pop(county, None)
                session, sheriff_to_pid = get_county_session(county)
                pid = sheriff_to_pid.get(sheriff)

            if not pid:
                self.send_error(
                    404,
                    f"Sheriff # {sheriff} not found in {county} County listings. "
                    f"It may have been sold or removed."
                )
                return

            detail_url = f"{BASE_URL}/Sales/SaleDetails?PropertyId={pid}"
            r = session.get(detail_url, timeout=15)
            r.raise_for_status()

            html = r.text
            inject = (
                '<div style="background:#1a1a2e;padding:10px 20px;font-family:sans-serif;">'
                '<a href="/" style="color:#e94560;text-decoration:none;font-weight:bold;">'
                '&larr; Back to Foreclosure Browser</a></div>'
            )
            html = html.replace("<body>", f"<body>{inject}", 1)

            content = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        except Exception as e:
            self.send_error(502, f"Failed to fetch detail page: {e}")

    def _handle_places(self, parsed):
        """Proxy Google Places Nearby Search to keep API key server-side."""
        params = parse_qs(parsed.query)
        lat = params.get("lat", [None])[0]
        lng = params.get("lng", [None])[0]
        place_type = params.get("type", ["school"])[0]
        radius = params.get("radius", ["1609"])[0]  # ~1 mile default

        if not lat or not lng:
            self.send_error(400, "Missing lat or lng parameter")
            return

        if not GOOGLE_API_KEY:
            self._json_response({"error": "No API key configured"}, 500)
            return

        try:
            url = "https://maps.googleapis.com/maps/api/place/nearbysearch/json"
            api_params = {
                "location": f"{lat},{lng}",
                "radius": radius,
                "type": place_type,
                "key": GOOGLE_API_KEY,
            }
            r = requests.get(url, params=api_params, timeout=10)
            data = r.json()

            # Strip unnecessary fields to reduce payload
            results = []
            for place in data.get("results", [])[:10]:
                results.append({
                    "name": place.get("name"),
                    "vicinity": place.get("vicinity"),
                    "rating": place.get("rating"),
                    "types": place.get("types", []),
                    "lat": place.get("geometry", {}).get("location", {}).get("lat"),
                    "lng": place.get("geometry", {}).get("location", {}).get("lng"),
                })

            self._json_response({"results": results})

        except Exception as e:
            self._json_response({"error": str(e)}, 502)

    def _handle_streetview(self, parsed):
        """Proxy Google Street View Static API image."""
        params = parse_qs(parsed.query)
        lat = params.get("lat", [None])[0]
        lng = params.get("lng", [None])[0]
        size = params.get("size", ["640x400"])[0]

        if not lat or not lng:
            self.send_error(400, "Missing lat or lng parameter")
            return

        if not GOOGLE_API_KEY:
            self.send_error(500, "No API key configured")
            return

        try:
            # First check metadata to see if imagery exists
            meta_url = (
                f"https://maps.googleapis.com/maps/api/streetview/metadata"
                f"?location={lat},{lng}&key={GOOGLE_API_KEY}"
            )
            meta_resp = requests.get(meta_url, timeout=10)
            meta = meta_resp.json()

            if meta.get("status") != "OK":
                self._json_response({"error": "No Street View imagery available"}, 404)
                return

            # Fetch the actual image
            img_url = (
                f"https://maps.googleapis.com/maps/api/streetview"
                f"?size={size}&location={lat},{lng}&key={GOOGLE_API_KEY}"
            )
            img_resp = requests.get(img_url, timeout=15)

            self.send_response(200)
            self.send_header("Content-Type", img_resp.headers.get("Content-Type", "image/jpeg"))
            self.send_header("Content-Length", str(len(img_resp.content)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(img_resp.content)

        except Exception as e:
            self.send_error(502, f"Street View proxy error: {e}")

    def _json_response(self, data, status=200):
        """Send a JSON response."""
        content = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format, *args):
        msg = args[0] if args else ""
        if "/detail" in msg or "/api/" in msg:
            super().log_message(format, *args)


def main():
    parser = argparse.ArgumentParser(description="Foreclosure Browser local server")
    parser.add_argument("--port", "-p", type=int, default=8080, help="Port (default: 8080)")
    parser.add_argument("--host", default="127.0.0.1", help="Host (default: 127.0.0.1)")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), ProxyHandler)
    print(f"Foreclosure Browser running at http://{args.host}:{args.port}")
    print(f"Serving files from: {STATIC_DIR}")
    print(f"Google API key: {'configured' if GOOGLE_API_KEY else 'NOT SET'}")
    print(f"Gemini API key: {'configured' if GEMINI_API_KEY else 'NOT SET (optional)'}")
    print("Proxies: /detail, /api/places, /api/streetview, /api/analyze, /api/config")
    print("Press Ctrl+C to stop\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.shutdown()


if __name__ == "__main__":
    main()
