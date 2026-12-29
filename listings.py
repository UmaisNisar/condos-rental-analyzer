#!/usr/bin/env python3
"""
Rental model + condos.ca listing parser + mock data.

condos.ca ships a flat, well-named record per listing (102 fields), so unlike a
feed we have to guess at, the mapping here is explicit. `parse_listing` pulls
the ~25 fields worth showing and leaves the rest.

The mock generator produces realistic downtown-Toronto condo rentals so the UI
and the scoring pipeline can be exercised with zero network access.
"""

import re
from dataclasses import dataclass, asdict, field
from datetime import datetime
from typing import Optional

SITE = "https://condos.ca"


@dataclass
class Rental:
    listing_id: str                # MLS number
    address: str
    city: str
    neighborhood: str
    property_type: str
    rent: Optional[int]            # monthly CAD
    beds: Optional[float]
    beds_plus: Optional[float]     # the "+1" den in a 2+1
    baths: Optional[float]
    sqft: Optional[int]
    sqft_exact: bool               # False when sqft is a range midpoint
    parking_spots: Optional[float]
    parking_included: bool
    locker: bool
    balcony: bool
    furnished: bool
    utilities_included: bool
    pets: str                      # Allowed / Restricted / No / Unknown
    exposure: str                  # N / SW / …
    days_on_market: Optional[int]
    listing_date: str
    available: str
    building_age: str
    maintenance_fee: Optional[int]
    brokerage: str
    image_url: str
    url: str
    description: str
    amenities: list = field(default_factory=list)
    features: list = field(default_factory=list)


# ---------------------------------------------------------------------------
# Coercion helpers — the feed mixes ints, numeric strings and nulls
# ---------------------------------------------------------------------------
def _to_int(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return int(v)
    m = re.search(r"[\d,]+", str(v))
    return int(m.group(0).replace(",", "")) if m else None


def _to_float(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.search(r"\d+(?:\.\d+)?", str(v))
    return float(m.group(0)) if m else None


def _flag(v):
    """condos.ca uses 1/0, "1"/"0" and "Yes"/"No" interchangeably."""
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v > 0
    return str(v).strip().lower() in ("1", "y", "yes", "true", "owned", "exclusive", "ensuite")


def _days_since(date_str):
    if not date_str:
        return None
    try:
        d = datetime.strptime(str(date_str)[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return None
    return max(0, (datetime.now() - d).days)


def normalize_type(raw):
    t = (raw or "").strip().lower()
    if not t:
        return "Other"
    if "town" in t or "row" in t:
        return "Townhouse"
    if "loft" in t:
        return "Loft"
    if "condo" in t or "apartment" in t or "apt" in t:
        return "Condo Apt"
    if "detached" in t:
        return "Detached"
    return (raw or "").strip().title()


def _pets(v):
    s = (str(v or "")).strip().lower()
    if not s:
        return "Unknown"
    if s.startswith("restrict"):
        return "Restricted"
    if s in ("n", "no", "0", "none"):
        return "No"
    if s in ("y", "yes", "1") or "allow" in s:
        return "Allowed"
    return v if isinstance(v, str) else "Unknown"


def _photo(raw):
    """Repliers CDN URLs are derived, not stored: IMG-<mls>_1.jpg?class=…&v=<n>."""
    base = raw.get("photo_base_url") or ""
    mls = raw.get("mls_number") or ""
    if not base or not mls or not _to_int(raw.get("photo_count")):
        return ""
    version = raw.get("photo_version")
    url = "%s%s_1.jpg?class=medium" % (base, mls)
    return url + ("&v=%s" % version if version is not None else "")


def _sqft(raw):
    """Point value when the feed has one, else the midpoint of its range."""
    exact = _to_int(raw.get("sqft"))
    if exact:
        return exact, str(raw.get("sqft_source") or "").lower() == "known"
    lo, hi = _to_int(raw.get("sqft_min")), _to_int(raw.get("sqft_max"))
    if lo and hi:
        return int((lo + hi) / 2), False
    return (lo or hi), False


def parse_listing(raw):
    """One condos.ca listing record -> Rental."""
    sqft, sqft_exact = _sqft(raw)
    parking = _to_float(raw.get("parking_spots"))
    path = str(raw.get("url") or "").lstrip("/")
    furnished_raw = str(raw.get("furnished") or "").strip().lower()

    return Rental(
        listing_id=str(raw.get("mls_number") or raw.get("id") or ""),
        address=str(raw.get("title") or "").strip(),
        city=str(raw.get("locality_name") or "").strip(),
        neighborhood=str(raw.get("neighbourhood_name") or "").strip(),
        property_type=normalize_type(raw.get("property_type") or raw.get("sub_type")
                                     or raw.get("home_type")),
        rent=_to_int(raw.get("asking_price")),
        beds=_to_float(raw.get("bedrooms")),
        beds_plus=_to_float(raw.get("bedrooms_plus")),
        baths=_to_float(raw.get("bathrooms")),
        sqft=sqft,
        sqft_exact=sqft_exact,
        parking_spots=parking,
        parking_included=(parking or 0) > 0,
        # locker_type "None" must not read as a locker; has_locker is the flag.
        locker=_flag(raw.get("has_locker")),
        balcony=_flag(raw.get("has_balcony")),
        furnished=furnished_raw in ("yes", "y", "1", "part", "partially"),
        # Not carried in the search feed — kept so the scoring model stays shared.
        utilities_included=False,
        pets=_pets(raw.get("pets_permitted")),
        exposure=str(raw.get("exposure") or "").strip(),
        days_on_market=_days_since(raw.get("entry_date")),
        listing_date=str(raw.get("entry_date") or "")[:10],
        available=str(raw.get("date_available") or "")[:10],
        building_age=str(raw.get("building_age") or "").strip(),
        maintenance_fee=_to_int(raw.get("maintenance_fee")),
        brokerage=str(raw.get("brokerage") or raw.get("brokerage_name") or "").strip(),
        image_url=_photo(raw),
        url="%s/%s" % (SITE, path) if path else SITE,
        description=str(raw.get("slogan") or "").strip(),
        amenities=[str(a) for a in (raw.get("amenities") or [])][:20],
        features=[str(t) for t in (raw.get("tags") or [])][:10],
    )


def parse_all(raw_listings):
    """List of condos.ca records -> list of Rental dicts."""
    out = []
    for x in raw_listings:
        if isinstance(x, dict):
            out.append(asdict(parse_listing(x)))
    return out


# ---------------------------------------------------------------------------
# Mock data — realistic downtown Toronto condo rentals, for offline demo
# ---------------------------------------------------------------------------
def generate_mock():
    import random
    rnd = random.Random(42)  # deterministic
    hoods = ["The Core", "CityPlace", "Entertainment District", "King West",
             "St. Lawrence", "Harbourfront", "Distillery District", "Corktown"]
    streets = ["Bay Street", "Fort York Boulevard", "King Street W", "Front Street E",
               "Queens Quay W", "Blue Jays Way", "Richmond Street E", "Navy Wharf Court"]
    out = []
    for i in range(40):
        beds = rnd.choice([1, 1, 2, 2, 2, 3])
        plus = rnd.choice([0, 0, 0, 1])
        baths = 1 if beds == 1 else rnd.choice([2, 2, 2, 3])
        sqft = {1: 560, 2: 810, 3: 1120}[beds] + rnd.randint(-70, 160)
        park = rnd.random() < 0.72
        lock = rnd.random() < 0.66
        furn = rnd.random() < 0.18
        # a rough market model, plus noise, so some units land above/below
        base = 1850 + beds * 620 + plus * 180 + baths * 190 + (sqft - 700) * 0.75
        rent = int(base + rnd.randint(-320, 380) + (250 if park else 0) + (60 if lock else 0))
        mls = "C13%05d" % (50000 + i * 137)
        out.append(Rental(
            listing_id=mls,
            address="%d - %d %s" % (rnd.randint(2, 45) * 100 + rnd.randint(1, 12),
                                    rnd.randint(10, 900), rnd.choice(streets)),
            city="Toronto",
            neighborhood=rnd.choice(hoods),
            property_type=rnd.choice(["Condo Apt"] * 6 + ["Townhouse", "Loft"]),
            rent=rent, beds=float(beds), beds_plus=float(plus) or None,
            baths=float(baths), sqft=sqft, sqft_exact=rnd.random() < 0.4,
            parking_spots=1.0 if park else 0.0, parking_included=park,
            locker=lock, balcony=rnd.random() < 0.8, furnished=furn,
            utilities_included=False,
            pets=rnd.choice(["Restricted", "Restricted", "No", "Allowed"]),
            exposure=rnd.choice(["N", "S", "E", "W", "SW", "NE", "SE", "NW"]),
            days_on_market=rnd.choice([1, 3, 6, 11, 18, 27, 41, 55]),
            listing_date="2026-07-18",
            available=rnd.choice(["2026-08-15", "2026-09-01", "2026-09-15", "2026-10-01"]),
            building_age=rnd.choice(["0-5", "6-10", "11-15", "18"]),
            maintenance_fee=None,
            brokerage="DEMO REALTY INC.",
            image_url="",
            url="https://condos.ca/toronto",
            description="",
            amenities=["Concierge", "Gym", "Visitor Parking"],
            features=["High-Rise"],
        ))
    # inject the kinds of junk a real feed carries, so outlier handling shows
    out[4].rent = 1
    out[9].rent = 24500
    out[14].sqft = None
    return out


if __name__ == "__main__":
    ms = generate_mock()
    print("generated %d mock rentals" % len(ms))
    print(asdict(ms[0]))
