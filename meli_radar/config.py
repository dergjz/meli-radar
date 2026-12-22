"""Paths, tunable parameters and .env loading."""
import csv
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("MELI_DATA_DIR", ROOT / "data"))
API_URL = os.environ.get("MELI_API_URL", "https://api.mercadolibre.com")
SITE = "MCO"
BOGOTA = timezone(timedelta(hours=-5))  # Colombia has no daylight saving time

# --- Tunable parameters ---
PRODUCTS_PER_QUERY = 10    # size of the fixed panel for each query
CANDIDATES_TO_CHECK = 40   # search results inspected to fill the panel
VISIT_ITEMS = 3            # listings per product whose visits are requested
VISIT_DAYS = 30            # days of visit history requested on each run
VISIT_LAG_DAYS = 2         # the API publishes visits up to 48 h late
REQUEST_PAUSE = 0.2        # seconds between calls
SEASONS = [("12-01", "01-06", "holiday")]  # (start, end, name) as month-day

# Signal thresholds. These are our own criteria, not industry standards.
SIGNAL_VISITS_UP = 10.0
SIGNAL_SELLERS_STABLE = 5.0
SIGNAL_SELLERS_UP = 10.0
SIGNAL_PRICE_DOWN = -3.0


def today() -> date:
    return datetime.now(BOGOTA).date()


def season(day: date) -> str:
    month_day = day.strftime("%m-%d")
    for start, end, name in SEASONS:
        if start <= end:
            inside = start <= month_day <= end
        else:  # the season crosses the new year
            inside = month_day >= start or month_day <= end
        if inside:
            return name
    return "regular"


def load_env(path: Path = ROOT / ".env") -> None:
    """Load KEY=value lines. Variables already set in the system take priority."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def load_searches(path: Path = ROOT / "searches.csv") -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        searches = [
            {
                "query": row["query"].strip(),
                "min_price": float(row["min_price"] or 0),
                "max_price": float(row["max_price"] or "inf"),
            }
            for row in csv.DictReader(f)
            if row["query"].strip()
        ]
    if not searches:
        raise ValueError("searches.csv has no queries")
    return searches
