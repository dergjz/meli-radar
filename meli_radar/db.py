"""SQLite database schema."""
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS panel (           -- products we always track
    query TEXT, product_id TEXT, name TEXT, since TEXT, active INTEGER DEFAULT 1,
    PRIMARY KEY (query, product_id));
CREATE TABLE IF NOT EXISTS categories (
    query TEXT PRIMARY KEY, category_id TEXT, name TEXT);
CREATE TABLE IF NOT EXISTS readings (        -- what could be read each day
    date TEXT, product_id TEXT, status TEXT CHECK (status IN ('ok', 'no_offers')),
    PRIMARY KEY (date, product_id));
CREATE TABLE IF NOT EXISTS offers (
    date TEXT, product_id TEXT, item_id TEXT, seller_id INTEGER, price REAL,
    is_full INTEGER, is_official_store INTEGER, free_shipping INTEGER,
    PRIMARY KEY (date, product_id, item_id));
CREATE TABLE IF NOT EXISTS trends (          -- list_id = MCO (site-wide) or a category
    date TEXT, list_id TEXT, position INTEGER, keyword TEXT,
    PRIMARY KEY (date, list_id, position));
CREATE TABLE IF NOT EXISTS visits (          -- one row per listing and day
    item_id TEXT, product_id TEXT, date TEXT, visits INTEGER,
    PRIMARY KEY (item_id, date));
CREATE TABLE IF NOT EXISTS runs (
    started_at TEXT, date TEXT, status TEXT, warnings TEXT);
"""


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DATA_DIR / "radar.db")
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con
