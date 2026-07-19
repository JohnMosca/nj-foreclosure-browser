#!/usr/bin/env python3
"""
Foreclosure listing scraper for all NJ counties on CivilView.
Scrapes from https://salesweb.civilview.com/Sales/SalesSearch
Enriches with Google Geocoding (precise lat/lng + place_id) and
NJGIN parcel data (assessed values, lot size, year built, property class).

Requirements (pip install):
    requests
    beautifulsoup4
"""

import argparse
import json
import os
import random
import re
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE_URL = "https://salesweb.civilview.com"
SEARCH_URL = f"{BASE_URL}/Sales/SalesSearch"
DETAIL_URL_PREFIX = f"{BASE_URL}/Sales/SaleDetails?PropertyId="
DETAIL_DELAY = 0.3  # seconds between detail page requests (be polite)
GEOCODE_DELAY = 0.05  # seconds between geocoding requests

GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "").strip()

# All NJ counties available on CivilView
COUNTIES = {
    25: "Atlantic",
    7: "Bergen",
    3: "Burlington",
    1: "Camden",
    52: "Cape May",
    6: "Cumberland",
    2: "Essex",
    19: "Gloucester",
    10: "Hudson",
    32: "Hunterdon",
    73: "Middlesex",
    8: "Monmouth",
    9: "Morris",
    85: "Ocean",
    17: "Passaic",
    20: "Salem",
    15: "Union",
}

MAX_RETRIES = 3
RETRY_DELAY = 2  # seconds

# NJGIN Parcels ArcGIS REST endpoint (Parcels + MOD-IV Composite, Web Mercator)
NJGIN_PARCELS_URL = (
    "https://services2.arcgis.com/XVOqAjTOJ5P6ngMu/arcgis/rest/services/"
    "Parcels_Composite_NJ_WM/FeatureServer/0/query"
)

# ---------------------------------------------------------------------------
# City -> (lat, lng) lookup (fallback if Google Geocoding fails)
# ---------------------------------------------------------------------------

CITY_COORDS: Dict[str, Tuple[float, float]] = {
    # Camden County
    "SICKLERVILLE": (39.7284, -74.9726),
    "CAMDEN": (39.9259, -75.1196),
    "CHERRY HILL": (39.9348, -74.9519),
    "LINDENWOLD": (39.8237, -74.9878),
    "GLOUCESTER CITY": (39.8915, -75.1166),
    "BLACKWOOD": (39.7944, -75.0621),
    "PENNSAUKEN": (39.9561, -75.0580),
    "ATCO": (39.7819, -74.8898),
    "AUDUBON": (39.8910, -75.0728),
    "BELLMAWR": (39.8663, -75.0935),
    "BARRINGTON": (39.8651, -75.0556),
    "BERLIN": (39.7912, -74.9291),
    "CLEMENTON": (39.8112, -74.9830),
    "COLLINGSWOOD": (39.9162, -75.0712),
    "GLENDORA": (39.8385, -75.0726),
    "HADDON HEIGHTS": (39.8783, -75.0647),
    "HADDONFIELD": (39.8912, -75.0378),
    "HADDON TOWNSHIP": (39.9015, -75.0647),
    "LAUREL SPRINGS": (39.8212, -75.0054),
    "LAWNSIDE": (39.8666, -75.0289),
    "MAGNOLIA": (39.8566, -75.0398),
    "MERCHANTVILLE": (39.9479, -75.0637),
    "MOUNT EPHRAIM": (39.8782, -75.0935),
    "OAKLYN": (39.9015, -75.0851),
    "PINE HILL": (39.7873, -74.9908),
    "PINEHILL": (39.7873, -74.9908),
    "RUNNEMEDE": (39.8524, -75.0684),
    "SOMERDALE": (39.8424, -75.0222),
    "STRATFORD": (39.8282, -75.0151),
    "VOORHEES": (39.8449, -74.9549),
    "VOORHEES TOWNSHIP": (39.8449, -74.9549),
    "TOWNSHIP OF VOORHEES": (39.8449, -74.9549),
    "WATERFORD WORKS": (39.7415, -74.8437),
    "WATERFORD": (39.7415, -74.8437),
    "WINSLOW": (39.7031, -74.8641),
    "WINSLOW TWP": (39.7031, -74.8641),
    "WINSLOW TOWNSHIP": (39.7031, -74.8641),
    "CHESILHURST": (39.7312, -74.8812),
    "TOWNSHIP OF GLOUCESTER": (39.7944, -75.0621),
    "GLOUCESTER TWP": (39.7944, -75.0621),
    "GLOUCESTER": (39.7944, -75.0621),
    "PORT REPUBLIC": (39.5186, -74.4892),
    "WEST BERLIN": (39.8015, -74.9391),
    "BELLMAWR BOROUGH": (39.8663, -75.0935),
    "PINE HILL BOROUGH": (39.7873, -74.9908),
    "SOMERDALE BOROUGH": (39.8424, -75.0222),
    "BOROUGH OF RUNNEMEDE": (39.8524, -75.0684),
    "SICKLERVILLE (WINSLOW TWP)": (39.7284, -74.9726),
    "HAMMONTON": (39.6365, -74.8023),
    "NORTH BRUNSWICK": (40.4543, -74.4788),
    "FAIRFIELD": (40.8827, -74.3064),
    "CLIFTON": (40.8584, -74.1638),
    # Gloucester County
    "SEWELL": (39.7484, -75.1028),
    "GLASSBORO": (39.7029, -75.1118),
    "WESTVILLE": (39.8659, -75.1316),
    "NATIONAL PARK": (39.8659, -75.1770),
    "WOODBURY": (39.8384, -75.1527),
    "DEPTFORD": (39.8280, -75.1223),
    "FRANKLINVILLE": (39.6237, -75.0779),
    "WILLIAMSTOWN": (39.6862, -75.0225),
    "MONROE": (39.6562, -75.0225),
    "MONROE TOWNSHIP": (39.6562, -75.0225),
    "PITMAN": (39.7319, -75.1315),
    "MULLICA HILL": (39.7389, -75.2243),
    "GIBBSTOWN": (39.8269, -75.2811),
    "MANTUA": (39.7869, -75.1746),
    "TURNERSVILLE": (39.7734, -75.0518),
    "WASHINGTON TOWNSHIP": (39.7734, -75.0518),
    "MICKLETON": (39.7866, -75.2412),
    "SWEDESBORO": (39.7479, -75.3105),
    "PAULSBORO": (39.8309, -75.2394),
    "CLAYTON": (39.6589, -75.0910),
    "WENONAH": (39.7930, -75.1492),
    "MT. ROYAL": (39.8089, -75.1943),
    "MT ROYAL": (39.8089, -75.1943),
    "HARRISON TOWNSHIP": (39.7479, -75.2213),
    "WEST DEPTFORD": (39.8384, -75.1827),
    "SOUTH HARRISON": (39.7179, -75.2543),
    "NEWFIELD": (39.5479, -75.0227),
    "MALAGA": (39.5779, -75.0527),
    "THOROFARE": (39.8480, -75.1877),
    "VINELAND": (39.4864, -75.0258),
}

# Sort city names by length descending so longest match wins first
CITY_NAMES_SORTED = sorted(CITY_COORDS.keys(), key=len, reverse=True)

DEFAULT_COORDS = (40.22, -74.76)  # approximate center of NJ


# ---------------------------------------------------------------------------
# Networking helpers
# ---------------------------------------------------------------------------

def fetch_with_retries(session: requests.Session, url: str, method: str = "GET",
                       data: Optional[dict] = None, retries: int = MAX_RETRIES) -> requests.Response:
    """Fetch a URL with retry logic."""
    for attempt in range(1, retries + 1):
        try:
            if method.upper() == "POST":
                resp = session.post(url, data=data, timeout=30)
            else:
                resp = session.get(url, timeout=30)
            resp.raise_for_status()
            return resp
        except requests.RequestException as exc:
            if attempt < retries:
                wait = RETRY_DELAY * attempt
                print(f"  [!] Request failed ({exc}), retrying in {wait}s "
                      f"(attempt {attempt}/{retries})...")
                time.sleep(wait)
            else:
                print(f"  [!] Request failed after {retries} attempts: {exc}")
                raise


# ---------------------------------------------------------------------------
# Address parsing
# ---------------------------------------------------------------------------

def _match_city(text_upper: str) -> Optional[str]:
    """Try to match a known city name at the end of the string."""
    cleaned = text_upper.rstrip(",").strip()
    for city_name in CITY_NAMES_SORTED:
        if cleaned.endswith(city_name):
            # Check word boundary: char before city must be space, comma, or start of string
            raw_prefix = cleaned[: len(cleaned) - len(city_name)]
            if raw_prefix == "" or raw_prefix[-1] in (" ", ","):
                return city_name
    return None


def parse_address(raw_address: str) -> dict:
    """Parse a raw address string into street, city, state, zip."""
    result = {
        "address": raw_address.strip(),
        "city": "UNKNOWN",
        "state": "NJ",
        "zip": "",
    }

    if not raw_address:
        return result

    # Normalize whitespace
    text = " ".join(raw_address.strip().split())
    upper_text = text.upper()

    # Find "NJ" as a standalone token
    nj_match = re.search(r'\bNJ\b', upper_text)

    if nj_match:
        before_nj = text[:nj_match.start()].strip().rstrip(",").strip()
        after_nj = text[nj_match.end():].strip()

        zip_match = re.match(r'(\d{5}(?:-\d{4})?)', after_nj)
        if zip_match:
            result["zip"] = zip_match.group(1)

        search_text = before_nj
    else:
        search_text = text.strip().rstrip(",").strip()

    # Strip parenthetical notes
    search_text = re.sub(r'\s*\([^)]*\)\s*$', '', search_text).strip()

    # Try to extract zip from end
    if not result["zip"]:
        zip_end = re.search(r'\s+(\d{5})\s*$', search_text)
        if zip_end:
            result["zip"] = zip_end.group(1)
            search_text = search_text[:zip_end.start()].strip()

    # City matching — try hardcoded list first (for known Camden/Gloucester cities)
    city = _match_city(search_text.upper())
    if city:
        result["city"] = city
        street = search_text[:len(search_text) - len(city)].strip().rstrip(",").strip()
        if street:
            result["address"] = street
        else:
            result["address"] = search_text.strip()
    else:
        # For statewide scraping: try splitting on last comma to get city
        # e.g. "123 MAIN ST, TRENTON" -> street="123 MAIN ST", city="TRENTON"
        parts = search_text.rsplit(",", 1)
        if len(parts) == 2 and parts[1].strip():
            candidate_city = parts[1].strip().upper()
            # Sanity check: city names are usually 1-3 words, no digits
            if len(candidate_city.split()) <= 4 and not re.search(r'\d', candidate_city):
                result["city"] = candidate_city
                result["address"] = parts[0].strip()
            else:
                result["address"] = search_text.strip()
        else:
            result["address"] = search_text.strip()

    return result


# ---------------------------------------------------------------------------
# Google Geocoding
# ---------------------------------------------------------------------------

_geocode_cache: Dict[str, dict] = {}


def google_geocode(address: str, city: str, state: str, zip_code: str) -> dict:
    """
    Geocode an address using Google Geocoding API.
    Returns dict with lat, lng, placeId, formattedAddress.
    Falls back to city-level coords on failure.
    """
    # Build full address string
    parts = [address]
    if city and city != "UNKNOWN":
        parts.append(city)
    parts.append(state)
    if zip_code:
        parts.append(zip_code)
    full_address = ", ".join(parts)

    # Check cache
    if full_address in _geocode_cache:
        return _geocode_cache[full_address]

    result = {"lat": None, "lng": None, "placeId": None, "formattedAddress": None}

    if not GOOGLE_API_KEY:
        # No API key — fall back to city-level jitter
        fallback = _city_fallback(city)
        result["lat"] = fallback[0]
        result["lng"] = fallback[1]
        _geocode_cache[full_address] = result
        return result

    try:
        url = (
            f"https://maps.googleapis.com/maps/api/geocode/json"
            f"?address={quote_plus(full_address)}&key={GOOGLE_API_KEY}"
        )
        resp = requests.get(url, timeout=10)
        data = resp.json()

        if data.get("status") == "OK" and data.get("results"):
            top = data["results"][0]
            loc = top["geometry"]["location"]
            result["lat"] = round(loc["lat"], 6)
            result["lng"] = round(loc["lng"], 6)
            result["placeId"] = top.get("place_id")
            result["formattedAddress"] = top.get("formatted_address")
        else:
            # Fallback to city-level
            fallback = _city_fallback(city)
            result["lat"] = fallback[0]
            result["lng"] = fallback[1]

    except Exception as exc:
        print(f"    [!] Geocoding failed for '{full_address}': {exc}")
        fallback = _city_fallback(city)
        result["lat"] = fallback[0]
        result["lng"] = fallback[1]

    _geocode_cache[full_address] = result
    return result


# Track jitter per city for fallback
_city_counter: Dict[str, int] = {}


def _city_fallback(city: str) -> Tuple[float, float]:
    """City-level coords with jitter (used when Google Geocoding fails)."""
    base = CITY_COORDS.get(city.upper(), DEFAULT_COORDS)
    count = _city_counter.get(city, 0)
    _city_counter[city] = count + 1
    jitter_lat = random.uniform(-0.002, 0.002)
    jitter_lng = random.uniform(-0.002, 0.002)
    return (round(base[0] + jitter_lat, 6), round(base[1] + jitter_lng, 6))


# ---------------------------------------------------------------------------
# NJGIN Parcel Data
# ---------------------------------------------------------------------------

# Property class code -> description
PROPERTY_CLASS_MAP = {
    "1": "Vacant Land",
    "2": "Residential",
    "3A": "Farm (Regular)",
    "3B": "Farm (Qualified)",
    "4A": "Commercial",
    "4B": "Industrial",
    "4C": "Apartment",
    "5A": "Railroad Class I",
    "5B": "Railroad Class II",
    "15A": "Public School",
    "15B": "Other School",
    "15C": "Public Property",
    "15D": "Church/Charitable",
    "15E": "Cemeteries/Graveyards",
    "15F": "Other Exempt",
}


def query_njgin_parcel(lat: float, lng: float) -> dict:
    """
    Query NJ parcels ArcGIS REST API for parcel data at given coordinates.
    Returns dict with assessed values, lot size, year built, property class, etc.
    """
    result = {
        "assessedLand": None,
        "assessedImprovement": None,
        "assessedTotal": None,
        "lotSize": None,
        "lotSqFt": None,
        "propertyClass": None,
        "yearBuilt": None,
        "buildingDesc": None,
    }

    if lat is None or lng is None:
        return result

    try:
        params = {
            "where": "1=1",
            "geometry": json.dumps({"x": lng, "y": lat, "spatialReference": {"wkid": 4326}}),
            "geometryType": "esriGeometryPoint",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "*",
            "returnGeometry": "false",
            "f": "json",
            "inSR": "4326",
        }

        resp = requests.get(NJGIN_PARCELS_URL, params=params, timeout=15)
        data = resp.json()

        features = data.get("features", [])
        if not features:
            return result

        attrs = features[0].get("attributes", {})

        # Assessed values — actual NJGIN field names
        land = _get_numeric(attrs, "LAND_VAL", "LAND_ASMT", "LANDVALUE")
        impr = _get_numeric(attrs, "IMPRVT_VAL", "IMPR_ASMT", "IMPRVALUE")
        total = _get_numeric(attrs, "NET_VALUE", "TOTAL_ASMT", "TOTALVALUE")

        if land is not None:
            result["assessedLand"] = land
        if impr is not None:
            result["assessedImprovement"] = impr
        if total is not None:
            result["assessedTotal"] = total
        elif land is not None and impr is not None:
            result["assessedTotal"] = land + impr

        # Lot size — Shape__Area is in sq meters (Web Mercator), CALC_ACRE is acres
        acreage = _get_numeric(attrs, "CALC_ACRE")
        lot_sqft = None
        shape_area = _get_numeric(attrs, "Shape__Area")
        if shape_area and shape_area > 10:
            lot_sqft = round(shape_area * 10.7639)  # sq meters -> sq feet

        if acreage and acreage > 0:
            result["lotSqFt"] = round(acreage * 43560)
            result["lotSize"] = f"{acreage:.2f} acres"
        elif lot_sqft and lot_sqft > 100:
            result["lotSqFt"] = lot_sqft
            acres = lot_sqft / 43560
            result["lotSize"] = f"{acres:.2f} acres" if acres >= 0.1 else f"{lot_sqft:,} sqft"

        # Property class
        prop_class = _get_str(attrs, "PROP_CLASS", "PROPERTY_CLASS", "PROPCLASS")
        if prop_class:
            desc = PROPERTY_CLASS_MAP.get(prop_class.upper().strip(), prop_class)
            result["propertyClass"] = desc

        # Year built
        year = _get_numeric(attrs, "YR_CONSTR", "YR_BUILT", "YEAR_BUILT")
        if year and 1700 < year < 2030:
            result["yearBuilt"] = int(year)

        # Building description
        bldg = _get_str(attrs, "BLDG_DESC", "BUILDING_DESC", "BLDGDESC")
        if bldg:
            result["buildingDesc"] = bldg

    except Exception as exc:
        print(f"    [!] NJGIN query failed at ({lat}, {lng}): {exc}")

    return result


def _get_numeric(attrs: dict, *keys) -> Optional[float]:
    """Try multiple field names, return first non-null numeric value."""
    for key in keys:
        val = attrs.get(key)
        if val is not None:
            try:
                v = float(val)
                if v > 0:
                    return v
            except (ValueError, TypeError):
                pass
    return None


def _get_str(attrs: dict, *keys) -> Optional[str]:
    """Try multiple field names, return first non-empty string."""
    for key in keys:
        val = attrs.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return None


# ---------------------------------------------------------------------------
# Upset / Judgment extraction (county-specific formats)
# ---------------------------------------------------------------------------

def _extract_dollar(text: str) -> Optional[float]:
    """Extract the first dollar amount from text."""
    m = re.search(r'\$\s*([\d,]+\.?\d*)', text)
    if m:
        try:
            val = float(m.group(1).replace(',', ''))
            if val > 0:
                return val
        except ValueError:
            pass
    return None


def _extract_upset_and_judgment(page_text: str) -> Tuple[Optional[float], Optional[float]]:
    """
    Extract upset amount and judgment from a CivilView detail page.

    County formats discovered:
    - Camden/Gloucester: "Approx. Upset*:" div label, "UPSET BID AMOUNT" in description
    - Atlantic: "Upset Amount:" div label
    - Burlington: "APPROXIMATE GOOD FAITH ESTIMATE OF UPSET PRICE: $X" in description
    - Cape May: "Minimum Bid:" div label, "Approx. Judgment*:" div label
    - Hudson: "Good Faith Upset*:" div label (often empty), "Judgment:" div label,
              "THE AMOUNT DUE AND OWING IS $X" in description
    - Hunterdon/Middlesex/Monmouth: various combinations of the above
    """
    soup = BeautifulSoup(page_text, "html.parser")
    upset = None
    judgment = None

    # --- Strategy 1: Label/value div pairs ---
    # CivilView uses Bootstrap grid: <div class="col-sm-4">Label:</div><div class="col-sm-8">$Value</div>
    # Only process leaf divs (no child divs) to avoid double-matching from parent containers
    for div in soup.find_all("div"):
        if div.find("div"):
            continue  # skip parent divs — only process leaf-level text
        text = div.get_text(strip=True)
        if not text or len(text) > 200:
            continue

        text_upper = text.upper()

        # Identify upset-like labels
        is_upset_label = any(kw in text_upper for kw in [
            'UPSET', 'MINIMUM BID', 'BID AMOUNT',
        ])
        # Identify judgment-like labels (but not if it also says upset)
        is_judgment_label = 'JUDGMENT' in text_upper and 'UPSET' not in text_upper

        if not is_upset_label and not is_judgment_label:
            continue

        # Try to extract dollar amount from the next sibling div
        amount = None
        next_sib = div.find_next_sibling("div")
        if next_sib:
            amount = _extract_dollar(next_sib.get_text(strip=True))

        # Also check within this div itself (some formats: "Upset Amount: $259,088.61")
        if amount is None:
            amount = _extract_dollar(text)

        if amount is None or amount <= 0:
            continue

        if is_upset_label and upset is None:
            upset = amount
        elif is_judgment_label and judgment is None:
            judgment = amount

    # --- Strategy 2: Free-text patterns in the full page text ---
    # Some counties put the upset/judgment in the Description field as prose
    full_text = soup.get_text(" ", strip=True)

    if upset is None:
        text_patterns = [
            r'UPSET\s+(?:BID\s+)?AMOUNT[^\d$]{0,100}\$([\d,]+\.?\d*)',
            r'UPSET\s+PRICE[^\d$]{0,50}\$([\d,]+\.?\d*)',
            r'AMOUNT\s+DUE\s+AND\s+OWING[^\d$]{0,30}\$([\d,]+\.?\d*)',
            r'GOOD\s+FAITH\s+ESTIMATE[^\d$]{0,100}\$([\d,]+\.?\d*)',
            r'MINIMUM\s+BID[^\d$]{0,50}\$([\d,]+\.?\d*)',
        ]
        for pattern in text_patterns:
            m = re.search(pattern, full_text, re.I)
            if m:
                try:
                    val = float(m.group(1).replace(',', ''))
                    if val > 0:
                        upset = val
                        break
                except ValueError:
                    pass

    if judgment is None:
        m = re.search(r'JUDGMENT[^\d$]{0,80}\$([\d,]+\.?\d*)', full_text, re.I)
        if m:
            try:
                val = float(m.group(1).replace(',', ''))
                if val > 0:
                    judgment = val
            except ValueError:
                pass

    return upset, judgment


# ---------------------------------------------------------------------------
# Scraping
# ---------------------------------------------------------------------------

def scrape_county(session: requests.Session, county_id: int,
                  county_name: str) -> List[dict]:
    """Scrape all foreclosure listings for a given county."""
    print(f"\n{'='*60}")
    print(f"  Scraping {county_name} County (countyId={county_id})")
    print(f"{'='*60}")

    # Step 1: GET the search page to pick up cookies
    print("  [1/2] Loading search page...")
    fetch_with_retries(session, SEARCH_URL)

    # Step 2: GET the search results with countyId query parameter
    print("  [2/2] Fetching listings...")
    search_params_url = f"{SEARCH_URL}?countyId={county_id}"
    resp = fetch_with_retries(session, search_params_url)

    # Parse results
    print("  Parsing results...")
    soup = BeautifulSoup(resp.text, "html.parser")

    listings = []

    # Find the results table
    table = soup.find("table", class_="table")
    if not table:
        tables = soup.find_all("table")
        for t in tables:
            if t.find("th") or t.find("td"):
                table = t
                break

    if not table:
        print("  [!] No results table found.")
        return listings

    rows = table.find_all("tr")
    header_row = rows[0] if rows else None

    col_map = {}
    if header_row:
        headers = header_row.find_all(["th", "td"])
        for idx, th in enumerate(headers):
            text = th.get_text(strip=True).upper()
            if "SHERIFF" in text:
                col_map["sheriff"] = idx
            elif "SALE" in text and "DATE" in text:
                col_map["sale_date"] = idx
            elif "PLAINTIFF" in text:
                col_map["plaintiff"] = idx
            elif "DEFENDANT" in text:
                col_map["defendant"] = idx
            elif "ADDRESS" in text or "PROPERTY" in text:
                col_map["address"] = idx

    data_rows = rows[1:]
    print(f"  Found {len(data_rows)} listing rows.")

    for row in data_rows:
        cells = row.find_all("td")
        if not cells or len(cells) < 3:
            continue

        # Extract PropertyId from "View Details" link
        property_id = ""
        links = row.find_all("a", href=True)
        for link in links:
            href = link["href"]
            pid_match = re.search(r'PropertyId=(\d+)', href)
            if pid_match:
                property_id = pid_match.group(1)
                break

        def get_cell(key: str, fallback_idx: int) -> str:
            idx = col_map.get(key, fallback_idx)
            if idx < len(cells):
                return cells[idx].get_text(strip=True)
            return ""

        sheriff_num = get_cell("sheriff", 1)
        sale_date_raw = get_cell("sale_date", 2)
        plaintiff = get_cell("plaintiff", 3)
        defendant = get_cell("defendant", 4)
        raw_address = get_cell("address", 5)

        # Parse the sale date into ISO format
        sale_date = sale_date_raw
        for fmt in ("%m/%d/%Y", "%m-%d-%Y", "%Y-%m-%d", "%m/%d/%y"):
            try:
                dt = datetime.strptime(sale_date_raw, fmt)
                sale_date = dt.strftime("%Y-%m-%d")
                break
            except ValueError:
                continue

        # Parse address
        parsed = parse_address(raw_address)

        listing = {
            "id": property_id,
            "sheriffNumber": sheriff_num,
            "saleDate": sale_date,
            "plaintiff": plaintiff,
            "defendant": defendant,
            "address": parsed["address"],
            "city": parsed["city"],
            "state": parsed["state"],
            "zip": parsed["zip"],
            "county": county_name,
            "lat": None,
            "lng": None,
            "placeId": None,
            "detailUrl": f"{DETAIL_URL_PREFIX}{property_id}" if property_id else "",
            # Enrichment fields (filled later)
            "assessedLand": None,
            "assessedImprovement": None,
            "assessedTotal": None,
            "lotSize": None,
            "lotSqFt": None,
            "propertyClass": None,
            "yearBuilt": None,
            "buildingDesc": None,
            "equityEstimate": None,
        }
        listings.append(listing)

    print(f"  Parsed {len(listings)} listings.")

    # -----------------------------------------------------------------------
    # Fetch detail pages for upset amounts
    # -----------------------------------------------------------------------
    print(f"\n  Fetching detail pages for upset amounts...")
    session.headers["Referer"] = search_params_url
    fetched = 0
    failed = 0
    for i, listing in enumerate(listings):
        if not listing["id"]:
            listing["upsetAmount"] = None
            listing["judgment"] = None
            continue
        detail_url = f"{DETAIL_URL_PREFIX}{listing['id']}"
        try:
            resp = fetch_with_retries(session, detail_url, retries=2)
            page_text = resp.text

            upset, judgment = _extract_upset_and_judgment(page_text)
            listing["upsetAmount"] = upset
            listing["judgment"] = judgment
            if upset is None and judgment is not None:
                listing["upsetAmount"] = judgment

            fetched += 1
            if (i + 1) % 20 == 0 or i == len(listings) - 1:
                print(f"    [{i+1}/{len(listings)}] fetched")
        except Exception:
            listing["upsetAmount"] = None
            listing["judgment"] = None
            failed += 1

        time.sleep(DETAIL_DELAY)

    with_upset = sum(1 for l in listings if l.get("upsetAmount") is not None)
    print(f"  Detail pages: {fetched} fetched, {failed} failed, {with_upset} with upset amounts")

    # -----------------------------------------------------------------------
    # Google Geocoding
    # -----------------------------------------------------------------------
    print(f"\n  Geocoding {len(listings)} addresses with Google...")
    geocoded_precise = 0
    geocoded_fallback = 0
    for i, listing in enumerate(listings):
        geo = google_geocode(
            listing["address"], listing["city"],
            listing["state"], listing["zip"]
        )
        listing["lat"] = geo["lat"]
        listing["lng"] = geo["lng"]
        listing["placeId"] = geo["placeId"]

        if geo["placeId"]:
            geocoded_precise += 1
        else:
            geocoded_fallback += 1

        if (i + 1) % 50 == 0 or i == len(listings) - 1:
            print(f"    [{i+1}/{len(listings)}] geocoded")

        time.sleep(GEOCODE_DELAY)

    print(f"  Geocoding: {geocoded_precise} precise, {geocoded_fallback} city-fallback")

    # -----------------------------------------------------------------------
    # NJGIN Parcel Data Enrichment
    # -----------------------------------------------------------------------
    print(f"\n  Querying NJGIN parcels for {len(listings)} listings...")
    parcel_found = 0
    parcel_failed = 0
    for i, listing in enumerate(listings):
        if listing["lat"] is None or listing["lng"] is None:
            parcel_failed += 1
            continue

        parcel = query_njgin_parcel(listing["lat"], listing["lng"])

        listing["assessedLand"] = parcel["assessedLand"]
        listing["assessedImprovement"] = parcel["assessedImprovement"]
        listing["assessedTotal"] = parcel["assessedTotal"]
        listing["lotSize"] = parcel["lotSize"]
        listing["lotSqFt"] = parcel["lotSqFt"]
        listing["propertyClass"] = parcel["propertyClass"]
        listing["yearBuilt"] = parcel["yearBuilt"]
        listing["buildingDesc"] = parcel["buildingDesc"]

        if parcel["assessedTotal"] is not None:
            parcel_found += 1
        else:
            parcel_failed += 1

        # Calculate equity estimate: assessed total - upset amount
        if parcel["assessedTotal"] is not None and listing.get("upsetAmount") is not None:
            listing["equityEstimate"] = round(parcel["assessedTotal"] - listing["upsetAmount"], 2)

        if (i + 1) % 50 == 0 or i == len(listings) - 1:
            print(f"    [{i+1}/{len(listings)}] queried")

        time.sleep(0.1)  # be polite to NJGIN

    print(f"  Parcels: {parcel_found} found, {parcel_failed} no data")

    return listings


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Scrape NJ foreclosure listings from CivilView SalesWeb."
    )
    parser.add_argument(
        "--output", "-o",
        default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data.json"),
        help="Output JSON file path (default: data.json in script directory)",
    )
    args = parser.parse_args()

    print("=" * 60)
    print("  NJ Foreclosure Scraper (v2 — enriched)")
    print(f"  Target: {SEARCH_URL}")
    print(f"  Counties: {', '.join(f'{name} (id={cid})' for cid, name in COUNTIES.items())}")
    print(f"  Google API key: {'configured' if GOOGLE_API_KEY else 'NOT SET'}")
    print(f"  Output: {args.output}")
    print("=" * 60)

    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
    })

    all_listings: List[dict] = []

    for county_id, county_name in COUNTIES.items():
        try:
            listings = scrape_county(session, county_id, county_name)
            all_listings.extend(listings)
        except Exception as exc:
            print(f"\n  [ERROR] Failed to scrape {county_name} County: {exc}")
            continue

        time.sleep(1)

    # Build output
    output = {
        "lastUpdated": datetime.now(timezone.utc).isoformat(),
        "listings": all_listings,
    }

    # Write JSON
    output_path = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    # Summary
    print(f"\n{'='*60}")
    print("  SUMMARY")
    print(f"{'='*60}")
    print(f"  Total listings: {len(all_listings)}")
    for county_id, county_name in COUNTIES.items():
        county_count = sum(1 for l in all_listings if l["county"] == county_name)
        print(f"    {county_name} County: {county_count}")
    with_place = sum(1 for l in all_listings if l.get("placeId"))
    with_assessed = sum(1 for l in all_listings if l.get("assessedTotal"))
    with_equity = sum(1 for l in all_listings if l.get("equityEstimate") is not None)
    print(f"  Precisely geocoded (placeId): {with_place}")
    print(f"  With assessed value: {with_assessed}")
    print(f"  With equity estimate: {with_equity}")
    print(f"  Output written to: {output_path}")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    main()
