"""Usage: python -m meli_radar {probe,collect,refill,exclude,export,authorize}"""
import argparse
import logging
import os
import sys
import urllib.parse
from logging.handlers import RotatingFileHandler

from . import config, db
from .api import APIError, Client, CredentialsError
from .collect import collect
from .report import export


def probe(api: Client, query: str) -> bool:
    """Call each resource once. Return True if the essential ones respond."""
    available = {}

    def check(name, function):
        try:
            result = function()
            available[name] = True
            sample = result[0] if isinstance(result, list) and result else result
            text = ", ".join(sample) if isinstance(sample, dict) else str(sample)
            print(f"{name:<22} 200   {text[:90]}")
            return result
        except APIError as e:
            available[name] = False
            print(f"{name:<22} {e.status or 'no connection'}")
        except (KeyError, TypeError, IndexError) as e:
            available[name] = False
            print(f"{name:<22} 200   unexpected format: {type(e).__name__} {e}")

    print(f"{'resource':<22} HTTP  sample")
    check("trends", api.trends)
    category = check("categories", lambda: api.find_category(query))
    products = check("products", lambda: api.search_products(query, 10)) or []
    offers = []
    for product in products:  # some products have no sellers today
        try:
            offers = api.offers(product["id"])
        except APIError:
            break
        if offers:
            break
    if products:
        check("offers", lambda: api.offers(product["id"]))
    if offers:
        check("visits", lambda: api.visits(offers[0]["item_id"], 2))
    if category:
        check("best_sellers (unused)",
              lambda: api.get(f"/highlights/{config.SITE}/category/{category[0]}"))
    ready = bool(available.get("products") and available.get("offers") and offers)
    print("\nResult:", "ready to collect" if ready
          else "essential resources are missing (products and offers)")
    return ready


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="meli_radar")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("probe", help="check which API resources respond")
    p.add_argument("--query", default="juego de brocas")
    commands.add_parser("collect", help="daily extraction and export")
    commands.add_parser("refill", help="same as collect, and fills the free panel slots")
    p = commands.add_parser("exclude", help="remove irrelevant products from the panel")
    p.add_argument("product_id", nargs="+")
    commands.add_parser("export", help="rebuild the CSV files without calling the API")
    p = commands.add_parser("authorize", help="user authorization (only if 'probe' requires it)")
    p.add_argument("code", nargs="?")
    args = parser.parse_args(argv)

    config.load_env()
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", force=True,
        handlers=[RotatingFileHandler(config.DATA_DIR / "radar.log", maxBytes=1_000_000,
                                      backupCount=3, encoding="utf-8")])
    log = logging.getLogger("meli_radar")
    con = None
    try:
        if args.command == "authorize":
            api = Client()
            if args.code:
                api.authorize(args.code)
                print("Authorization saved.")
            else:
                print("Open this link, authorize, and copy the value of 'code' from the final address:\n"
                      "https://auth.mercadolibre.com.co/authorization?" + urllib.parse.urlencode(
                          {"response_type": "code", "client_id": api.client_id,
                           "redirect_uri": os.environ.get("MELI_REDIRECT_URI", "")}))
            return 0
        if args.command == "probe":
            return 0 if probe(Client(), args.query) else 1

        con = db.connect()
        searches = config.load_searches()
        if args.command == "exclude":
            with con:
                excluded = sum(con.execute("UPDATE panel SET active=0 WHERE product_id=?", (p,)).rowcount
                               for p in args.product_id)
            print(f"{excluded} rows excluded. Run 'refill' to replace them.")
            export(con, searches)
            return 0
        if args.command == "export":
            print(f"{len(export(con, searches))} rows in {config.DATA_DIR / 'summary.csv'}")
            return 0

        status, warnings, failed_queries = collect(
            con, Client(), searches, config.today(), refill=args.command == "refill")
        export(con, searches)
        for w in warnings:
            log.warning(w)
        log.info("Status: %s", status)
        print(f"Status: {status}. Queries with problems: {len(failed_queries)} of {len(searches)}.")
        for w in warnings[:15]:
            print(" -", w)
        # 1 = notify the user: total failure or more than 2 incomplete queries
        return 1 if status == "failed" or len(failed_queries) > 2 else 0
    except (CredentialsError, APIError, ValueError, KeyError, OSError) as e:
        log.exception("Run interrupted")
        print(f"Error: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    finally:
        if con:
            con.close()


if __name__ == "__main__":
    sys.exit(main())
