# meli-radar

Tracks competition, prices, visits and search trends for a fixed panel of products on Mercado Libre Colombia, to decide which ones are worth investigating. **It does not measure sales**: the API does not expose other sellers' sales.

Read-only: it never publishes or changes anything on Mercado Libre. Requires Python 3.10 or later, with no other dependencies.

## Setup

1. Create an application at https://developers.mercadolibre.com.co with read permission.
2. Copy `.env.example` to `.env` and fill in the Client ID and Client Secret.
3. Check access: `python -m meli_radar probe`
4. If it ends with "ready to collect": `python -m meli_radar collect`

If step 3 says that Mercado Libre rejected the authentication, enable `offline_access` in the application, fill in `MELI_REDIRECT_URI` and run `python -m meli_radar authorize`. Open the link, authorize, copy the value of `code` from the final address, and run `python -m meli_radar authorize CODE`.

## Commands

| Command | What it does |
|---|---|
| `probe` | Calls each resource once and shows whether it responds |
| `collect` | Daily extraction and export. Repeating it on the same day does not duplicate data |
| `exclude ID ...` | Removes irrelevant products from the panel |
| `refill` | Collects and fills the free panel slots |
| `export` | Rebuilds the CSV files without calling the API |
| `authorize [CODE]` | User authorization, only if `probe` requires it |

Exit codes: `0` success, `1` failure or more than 2 incomplete queries, `2` configuration, credentials or connection error.

## Input

`searches.csv`: one query per row, with its price range in COP. Queries are in Spanish because they run against the Colombian site.

## Output (`data/` folder)

- `panel.csv`: tracked products, with links. **Review it on the first day.**
- `summary.csv`: one row per query and day.
- `radar.db`: full data in SQLite.
- `radar.log`: error log.

| Column in `summary.csv` | Meaning |
|---|---|
| `products_read` | Panel products that responded that day |
| `sellers` | Distinct sellers |
| `median_price` | Median of all new-condition listings |
| `site_trend_position`, `category_trend_position` | Position in Trends. `not_listed` = not there; empty = could not be read |
| `visits_7d` | 7-day visits of the tracked listings, not of the whole market |
| `..._change_7d_pct` | Change against 7 days earlier, only for products read on both dates |
| `signal` | Automatic reading |

An empty cell always means missing data. The program never estimates.

## Signals

| Signal | Rule |
|---|---|
| `investigate` | Visits +10% or more, and sellers +5% or less |
| `saturating` | Sellers +10% or more, and price −3% or lower |
| `neutral` | None of the above |
| `holiday_do_not_decide` | Some compared data falls between December 1 and January 6 |
| `no_history` | There is no comparable reading from 7 days earlier |
| `inconclusive_no_visits` | Visit data is missing |

The thresholds are our own criteria and can be changed in `meli_radar/config.py`. `investigate` means get quotes and review, not buy.

## Design decisions

- **Fixed panel.** Taking the top results every day would make a change in their order look like a price change.
- **Paired comparison.** A product that fails on one day is left out of both sides of the comparison.
- **Single-use refresh token.** The new one is saved before any other request; otherwise the next run would fail.
- **Tolerates blocked resources.** If trends or visits respond 403, the rest continues.

## Code

| File | Contents |
|---|---|
| `config.py` | Tunable parameters |
| `api.py` | Authentication, retries and requests |
| `db.py` | SQLite tables |
| `collect.py` | Panel and daily extraction |
| `report.py` | Indicators, signals and CSV |
| `__main__.py` | Commands |

Tests: `python -m unittest`. They use a fake API with made-up data.
