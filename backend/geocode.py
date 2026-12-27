"""Turn a typed delivery address into map coordinates with OpenStreetMap's Nominatim.

Only the PIN code, or an area name with the city, leaves the server. Flat, building and street
text is dropped: it is private, and building names match places in the wrong part of a city.

Usage policy (https://operations.osmfoundation.org/policies/nominatim/): one request a second
for the whole app, an identifying User-Agent, cached results and visible attribution. The limit
here holds for one server process. To use another provider, replace `search`.
"""

import json
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request

ATTRIBUTION = "© OpenStreetMap contributors"
URL = "https://nominatim.openstreetmap.org/search"

# The average restaurant position in each city of the supplied dataset.
CENTRES = {
    "Bengaluru": (12.968, 77.5871),
    "Chennai": (13.0689, 80.2747),
    "Delhi": (28.6225, 77.2146),
    "Hyderabad": (17.3892, 78.4804),
    "Mumbai": (19.059, 72.8782),
    "Pune": (18.5116, 73.8745),
}
SERVICE_KM = 50
# Result types that are a part of a city. Shops, bus stops, roads and buildings are not.
AREA_TYPES = {
    "postcode", "suburb", "neighbourhood", "quarter", "city_district", "residential",
    "locality", "hamlet", "village", "town", "city", "railway",
}  # fmt: skip
NOT_AN_AREA = re.compile(
    r"\b(flat|house|plot|door|floor|wing|tower|apartments?|apt|residency|society|heights|villa"
    r"|building|bldg|road|rd|street|st|lane|gali|cross|main|near|opp|opposite|behind|beside"
    r"|station|mall|hospital|school|college|temple|hostel|pg)\b"
)
# Words that name the whole city, state or country, or are the app's own placeholders.
TOO_WIDE = re.compile(
    r"\b(bengaluru|bangalore|chennai|madras|new delhi|delhi|hyderabad|mumbai|bombay|pune"
    r"|karnataka|tamil nadu|telangana|maharashtra|india|demo address|my current location)\b"
)
PIN = re.compile(r"(?<!\d)([1-9]\d{2}) ?(\d{3})(?!\d)")

_lock = threading.Lock()
_cache = {}
_last = 0.0


def km(a, b):
    lat, other = math.radians(a[0]), math.radians(b[0])
    h = (
        math.sin((other - lat) / 2) ** 2
        + math.cos(lat) * math.cos(other) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    )
    return 12742 * math.asin(min(1, math.sqrt(h)))


def areas(address):
    """Up to two parts of the address that look like area names, the widest first."""
    found = []
    for part in re.split(r"[,;\n]", PIN.sub("", address).lower()):
        part = re.sub(r"\b(sector|block|phase|stage)[ -]*\d+\w?\b|\b\d+(st|nd|rd|th) (block|phase|stage)\b", "", part)
        part = " ".join(TOO_WIDE.sub("", part).split()).strip(" -.")
        if len(part) > 2 and not re.search(r"\d", part) and not NOT_AN_AREA.search(part):
            found.append(part)
    return found[::-1][:2]


def search(params):
    """One cached Nominatim request. None means it could not be asked."""
    global _last
    query = urllib.parse.urlencode(
        dict(params, format="jsonv2", limit=5, countrycodes="in", **{"accept-language": "en"})
    )
    if query in _cache:
        return _cache[query]
    # Under load, give up rather than queue: the city centre is used instead.
    if not _lock.acquire(timeout=3):
        return None
    try:
        time.sleep(max(0.0, _last + 1.1 - time.monotonic()))
        request = urllib.request.Request(URL + "?" + query, headers={"User-Agent": "TwiggyGenie/0.1"})
        try:
            with urllib.request.urlopen(request, timeout=3) as reply:
                rows = json.load(reply)
        finally:
            _last = time.monotonic()
    except (OSError, ValueError):
        return None
    finally:
        _lock.release()
    if len(_cache) >= 2000:
        _cache.clear()
    _cache[query] = rows
    return rows


def find(address, city):
    """{lat, lng} for the address inside this city, or None."""
    if os.getenv("GEOCODE_ADDRESSES", "true").lower() != "true":
        return None
    lat, lng = CENTRES[city]
    box = f"{lng - 0.45},{lat + 0.45},{lng + 0.45},{lat - 0.45}"
    pin = PIN.search(address)
    queries = [{"postalcode": pin[1] + pin[2]}] if pin else []
    queries += [{"q": f"{a}, {city}", "viewbox": box, "bounded": 1} for a in areas(address)]
    for params in queries:
        for row in search(params) or []:
            point = float(row["lat"]), float(row["lon"])
            if row.get("addresstype") in AREA_TYPES and km(CENTRES[city], point) <= SERVICE_KM:
                return {"lat": point[0], "lng": point[1]}
    return None


def locate_address(old, new):
    """Coordinates for a profile being saved, reusing the stored ones when nothing moved."""
    if old.get("location_source") == "address" and all(
        old.get(k) == new[k] for k in ("city", "address")
    ):
        return {"lat": old["lat"], "lng": old["lng"]}
    return find(new["address"], new["city"])
