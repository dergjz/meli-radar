"""Compute the indicators for each query and export them to CSV."""
import csv
import statistics
import unicodedata
from collections import defaultdict
from datetime import date, timedelta

from . import config

COLUMNS = [
    "date", "season", "query", "panel_products", "products_read", "products_without_offers",
    "sellers", "listings", "min_price", "median_price", "max_price",
    "full_pct", "official_store_pct", "site_trend_position", "category_trend_position",
    "visits_7d", "sellers_change_7d_pct", "price_change_7d_pct", "visits_change_7d_pct",
    "signal",
]
STOPWORDS = {"de", "para", "la", "el", "con", "en", "y", "a", "los", "las"}  # queries are in Spanish


def stems(text: str) -> set[str]:
    """'Llaves de moto' -> {'llav', 'moto'}: no accents, stopwords or plurals."""
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    result = set()
    for word in plain.split():
        if word in STOPWORDS:
            continue
        if len(word) > 3:
            word = word.removesuffix("s").removesuffix("e")
        result.add(word)
    return result


def trend_position(query: str, keywords: list[tuple[int, str]]):
    """Best position of the query in a trends list.

    It matches when one term contains the other and they share at least two words.
    None = the list could not be read. "not_listed" = it was read and is not there.
    """
    if not keywords:
        return None
    target = stems(query)
    matches = [position for position, keyword in keywords
               if (s := stems(keyword)) and (s <= target or target <= s) and len(s & target) >= 2]
    return min(matches) if matches else "not_listed"


def pct_change(before, after):
    return round((after / before - 1) * 100, 1) if before and after is not None else None


def classify(row: dict) -> str:
    # Visits compare two weeks: none of them may fall in high season.
    day = date.fromisoformat(row["date"])
    visits_start = day - timedelta(days=config.VISIT_LAG_DAYS + 14)
    if any(config.season(d) != "regular" for d in (visits_start, day - timedelta(days=7), day)):
        return "holiday_do_not_decide"
    sellers, price, visits = (row["sellers_change_7d_pct"], row["price_change_7d_pct"],
                              row["visits_change_7d_pct"])
    if sellers is None or price is None:
        return "no_history"
    if sellers >= config.SIGNAL_SELLERS_UP and price <= config.SIGNAL_PRICE_DOWN:
        return "saturating"
    if visits is None:
        return "inconclusive_no_visits"
    if visits >= config.SIGNAL_VISITS_UP and sellers <= config.SIGNAL_SELLERS_STABLE:
        return "investigate"
    return "neutral"


def _visits(con, product_ids: list[str], day: date):
    """(7-day visits, change %) for listings with both weeks complete."""
    end = day - timedelta(days=config.VISIT_LAG_DAYS + 1)
    split, start = end - timedelta(days=6), end - timedelta(days=13)
    marks = ",".join("?" * len(product_ids))
    rows = con.execute(
        f"""SELECT SUM(CASE WHEN date < ? THEN visits END) AS before,
                   SUM(CASE WHEN date >= ? THEN visits END) AS after
            FROM visits WHERE product_id IN ({marks}) AND date BETWEEN ? AND ?
            GROUP BY item_id HAVING COUNT(*) = 14""",
        (split.isoformat(), split.isoformat(), *product_ids, start.isoformat(), end.isoformat()),
    ).fetchall()
    if not rows:
        return None, None
    before, after = sum(r["before"] for r in rows), sum(r["after"] for r in rows)
    return after, pct_change(before, after)


def daily_summary(con, query: str, day: date) -> dict | None:
    current, previous = day.isoformat(), (day - timedelta(days=7)).isoformat()
    panel = [r["product_id"] for r in con.execute(
        "SELECT product_id FROM panel WHERE query=? AND active=1 AND since<=?", (query, current))]
    if not panel:
        return None
    marks = ",".join("?" * len(panel))

    def load(d):
        statuses = {r["product_id"]: r["status"] for r in con.execute(
            f"SELECT * FROM readings WHERE date=? AND product_id IN ({marks})", (d, *panel))}
        offers = defaultdict(list)
        for r in con.execute(
                f"SELECT * FROM offers WHERE date=? AND product_id IN ({marks})", (d, *panel)):
            offers[r["product_id"]].append(r)
        return statuses, offers

    statuses, offers = load(current)
    if not statuses:
        return None
    previous_statuses, previous_offers = load(previous)
    all_offers = [o for product_offers in offers.values() for o in product_offers]
    prices = [o["price"] for o in all_offers]

    # Changes compare ONLY the products read on both dates.
    common = statuses.keys() & previous_statuses.keys()

    def count_sellers(source):
        return len({o["seller_id"] for p in common for o in source.get(p, [])})

    def median_price(product_offers):
        return statistics.median(o["price"] for o in product_offers)

    price_changes = [(median_price(offers[p]) / median_price(previous_offers[p]) - 1) * 100
                     for p in common if offers.get(p) and previous_offers.get(p)]

    def position(list_id):
        if list_id is None:
            return None
        return trend_position(query, [(r["position"], r["keyword"]) for r in con.execute(
            "SELECT position, keyword FROM trends WHERE date=? AND list_id=?", (current, list_id))])

    def share(field):
        return round(100 * sum(o[field] for o in all_offers) / len(all_offers), 1) if all_offers else None

    category = con.execute("SELECT category_id FROM categories WHERE query=?", (query,)).fetchone()
    visits, visits_change = _visits(con, panel, day)
    row = {
        "date": current, "season": config.season(day), "query": query,
        "panel_products": len(panel), "products_read": len(statuses),
        "products_without_offers": sum(s == "no_offers" for s in statuses.values()),
        "sellers": len({o["seller_id"] for o in all_offers}), "listings": len(all_offers),
        "min_price": min(prices, default=None),
        "median_price": statistics.median(prices) if prices else None,
        "max_price": max(prices, default=None),
        "full_pct": share("is_full"), "official_store_pct": share("is_official_store"),
        "site_trend_position": position(config.SITE),
        "category_trend_position": position(category["category_id"] if category else None),
        "visits_7d": visits,
        "sellers_change_7d_pct": (pct_change(count_sellers(previous_offers), count_sellers(offers))
                                  if common else None),
        "price_change_7d_pct": round(statistics.median(price_changes), 1) if price_changes else None,
        "visits_change_7d_pct": visits_change,
    }
    row["signal"] = classify(row)
    return row


def _write_csv(path, header, rows):
    # utf-8-sig so Excel shows accents correctly
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def export(con, searches: list[dict]) -> list[dict]:
    days = [r[0] for r in con.execute("SELECT DISTINCT date FROM readings ORDER BY date")]
    rows = [row for d in days for s in searches
            if (row := daily_summary(con, s["query"], date.fromisoformat(d)))]
    _write_csv(config.DATA_DIR / "summary.csv", COLUMNS, [[r[c] for c in COLUMNS] for r in rows])
    panel = con.execute(
        """SELECT p.query, p.product_id, p.name, p.since, p.active,
                  COUNT(o.item_id), MIN(o.price), MAX(o.price)
           FROM panel p LEFT JOIN offers o ON o.product_id = p.product_id
                AND o.date = (SELECT MAX(date) FROM readings)
           GROUP BY p.query, p.product_id ORDER BY p.query, p.active DESC, p.name""")
    _write_csv(config.DATA_DIR / "panel.csv",
               ["query", "product_id", "name", "since", "active", "listings", "min_price",
                "max_price", "url"],
               [[*r, f"https://www.mercadolibre.com.co/p/{r['product_id']}"] for r in panel])
    return rows
