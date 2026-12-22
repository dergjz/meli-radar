"""Daily extraction."""
import logging
import statistics
from datetime import date, datetime

from . import config
from .api import APIError, Client

log = logging.getLogger("meli_radar")


def _save_offers(con, day: str, product_id: str, offers: list[dict]) -> None:
    """Replace the reading of the day, so repeating a run never duplicates rows."""
    with con:
        con.execute("DELETE FROM offers WHERE date=? AND product_id=?", (day, product_id))
        con.executemany(
            "INSERT INTO offers VALUES (?,?,?,?,?,?,?,?)",
            [(day, product_id, o["item_id"], o.get("seller_id"), o.get("price"),
              (o.get("shipping") or {}).get("logistic_type") == "fulfillment",
              o.get("official_store_id") is not None,
              bool((o.get("shipping") or {}).get("free_shipping"))) for o in offers])
        con.execute("INSERT OR REPLACE INTO readings VALUES (?,?,?)",
                    (day, product_id, "ok" if offers else "no_offers"))


def _new_condition_offers(api: Client, product_id: str) -> list[dict]:
    """Only new products, with a price, in Colombian pesos."""
    return [o for o in api.offers(product_id)
            if o.get("condition", "new") == "new" and o.get("price")
            and o.get("currency_id", "COP") == "COP"]


def fill_panel(con, api: Client, search: dict, day: str) -> int:
    """Choose the products to track for a query.

    The panel stays fixed: if we took the top results every day, a change in their
    order would look like a change in price or competition.
    """
    query = search["query"]
    known = {r["product_id"] for r in con.execute(
        "SELECT product_id FROM panel WHERE query=?", (query,))}
    active = con.execute("SELECT COUNT(*) FROM panel WHERE query=? AND active=1",
                         (query,)).fetchone()[0]
    missing = config.PRODUCTS_PER_QUERY - active
    if missing <= 0:
        return 0
    added = 0
    for product in api.search_products(query, config.CANDIDATES_TO_CHECK):
        if added == missing:
            break
        if product["id"] in known:
            continue  # includes manually excluded products: they never come back
        offers = _new_condition_offers(api, product["id"])
        if not offers:
            continue
        median_price = statistics.median(o["price"] for o in offers)
        if not search["min_price"] <= median_price <= search["max_price"]:
            continue
        with con:
            con.execute("INSERT INTO panel (query, product_id, name, since) VALUES (?,?,?,?)",
                        (query, product["id"], product.get("name", ""), day))
        added += 1
    log.info("%s: %s products added to the panel", query, added)
    return added


def _save_trends(con, api: Client, day: str, list_id: str) -> None:
    keywords = api.trends(None if list_id == config.SITE else list_id)
    with con:
        con.execute("DELETE FROM trends WHERE date=? AND list_id=?", (day, list_id))
        con.executemany("INSERT INTO trends VALUES (?,?,?,?)",
                        [(day, list_id, i, k) for i, k in enumerate(keywords, 1)])


def collect(con, api: Client, searches: list[dict], run_date: date, refill: bool = False):
    """Return (status, warnings, failed_queries). status: ok, partial or failed."""
    day = run_date.isoformat()
    started_at = datetime.now(config.BOGOTA).isoformat(timespec="seconds")
    warnings: list[str] = []
    failed_queries: set[str] = set()
    blocked: set[str] = set()

    def attempt(resource: str, function, *args):
        """Run a secondary request. If it is blocked, do not insist during this run."""
        if resource in blocked:
            return None
        try:
            return function(*args)
        except APIError as e:
            if e.status in (401, 403):
                blocked.add(resource)
                warnings.append(f"{resource}: blocked (HTTP {e.status}); recorded as missing data")
            else:
                warnings.append(f"{resource}: {e}")
            return None

    # 1. Trends: the site-wide list and the category of each query
    attempt("trends", _save_trends, con, api, day, config.SITE)
    for search in searches:
        query = search["query"]
        if not con.execute("SELECT 1 FROM categories WHERE query=?", (query,)).fetchone():
            category = attempt("categories", api.find_category, query)
            if category:
                with con:
                    con.execute("INSERT INTO categories VALUES (?,?,?)", (query, *category))
    for row in con.execute("SELECT DISTINCT category_id FROM categories").fetchall():
        attempt("trends", _save_trends, con, api, day, row["category_id"])

    # 2. Offers and visits of the panel products
    read_ok: dict[str, bool] = {}  # a product can belong to several queries
    for search in searches:
        query = search["query"]
        try:
            is_new = not con.execute("SELECT 1 FROM panel WHERE query=?", (query,)).fetchone()
            if is_new or refill:
                fill_panel(con, api, search, day)
        except APIError as e:
            failed_queries.add(query)
            warnings.append(f"{query}: the panel could not be created ({e})")
        product_ids = [r["product_id"] for r in con.execute(
            "SELECT product_id FROM panel WHERE query=? AND active=1", (query,))]
        if not product_ids:
            failed_queries.add(query)
            if not any(w.startswith(f"{query}:") for w in warnings):
                warnings.append(f"{query}: no products in the price range")
        for product_id in product_ids:
            if product_id not in read_ok:
                try:
                    offers = _new_condition_offers(api, product_id)
                    _save_offers(con, day, product_id, offers)
                    read_ok[product_id] = True
                    for offer in offers[:config.VISIT_ITEMS]:
                        visits = attempt("visits", api.visits, offer["item_id"], config.VISIT_DAYS)
                        if visits:
                            with con:
                                con.executemany(
                                    "INSERT OR REPLACE INTO visits VALUES (?,?,?,?)",
                                    [(offer["item_id"], product_id, d, n) for d, n in visits.items()])
                except APIError as e:
                    read_ok[product_id] = False
                    warnings.append(f"{query} / {product_id}: {e}")
            if not read_ok[product_id]:
                failed_queries.add(query)

    if not any(read_ok.values()):
        status = "failed"
    else:
        status = "partial" if failed_queries or warnings else "ok"
    with con:
        con.execute("INSERT INTO runs VALUES (?,?,?,?)", (started_at, day, status, "\n".join(warnings)))
    return status, warnings, failed_queries
