import csv
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from meli_radar import __main__ as cli
from meli_radar import config, db
from meli_radar.api import APIError, Client, CredentialsError
from meli_radar.collect import collect
from meli_radar.report import daily_summary, trend_position
from tests.fake_api import FakeAPI

QUERY = "juego de brocas"
SEARCHES = [{"query": QUERY, "min_price": 80000, "max_price": 150000}]
TABLES = ("panel", "offers", "readings", "trends", "visits")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = FakeAPI()
        self.addCleanup(self.fake.close)
        for patch in (
                mock.patch.multiple(config, API_URL=self.fake.url, DATA_DIR=Path(self.tmp.name),
                                    REQUEST_PAUSE=0),
                mock.patch.dict(os.environ, MELI_CLIENT_ID="id", MELI_CLIENT_SECRET="SECRET")):
            patch.start()
            self.addCleanup(patch.stop)
        self.con = db.connect()
        self.addCleanup(self.con.close)

    def run_collect(self, day=None, **kwargs):
        self.fake.day = day or self.fake.day
        return collect(self.con, Client(), SEARCHES, self.fake.day, **kwargs)

    def counts(self):
        return [self.con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES]

    def first_product(self):
        return self.con.execute("SELECT product_id FROM panel").fetchone()[0]


class Authentication(Base):
    def test_single_use_refresh_token(self):
        Client().authorize("code")
        for _ in range(3):  # three runs with an expired access token
            client = Client()
            client.expires_at = 0
            client.trends()
        saved = json.loads((config.DATA_DIR / "tokens.json").read_text())
        self.assertEqual(saved["refresh_token"], self.fake.refresh_token)

    def test_401_refreshes_and_continues(self):
        client = Client()
        client.trends()
        self.fake.valid_tokens = set()
        self.assertEqual(len(client.trends()), 3)

    def test_error_does_not_show_secret(self):
        self.fake.accept_client_credentials = False
        with self.assertRaises(CredentialsError) as e:
            Client().trends()
        self.assertNotIn("SECRET", str(e.exception))

    def test_retries_then_gives_up(self):
        self.fake.failures = {"trends": [429, 500]}
        self.assertEqual(len(Client().trends()), 3)
        self.fake.failures = {"trends": [500] * 9}
        with self.assertRaises(APIError):
            Client().trends()


class Collection(Base):
    def test_panel_and_filters(self):
        self.fake.price = lambda pid, d: 5000 if pid.endswith("0") else 100000
        self.fake.sellers = lambda pid, d: 0 if pid.endswith("1") else 3
        status, warnings, _ = self.run_collect()
        self.assertEqual((status, warnings), ("ok", []))
        ids = [r[0] for r in self.con.execute("SELECT product_id FROM panel")]
        self.assertEqual(len(ids), 10)
        self.assertFalse([i for i in ids if i[-1] in "01"])
        self.assertEqual(self.con.execute("SELECT MIN(price) FROM offers").fetchone()[0], 100000)

    def test_same_day_rerun_does_not_duplicate(self):
        self.run_collect()
        before = self.counts()
        self.run_collect()
        self.assertEqual(before, self.counts())

    def test_later_failure_keeps_earlier_reading(self):
        self.run_collect()
        before = self.counts()
        self.fake.blocked = {"/items"}
        status, _, _ = self.run_collect()
        self.assertEqual(status, "failed")
        self.assertEqual(self.counts(), before)

    def test_blocked_visits_stay_empty(self):
        self.fake.blocked = {"/visits"}
        status, warnings, failed = self.run_collect()
        self.assertEqual((status, len(warnings), failed), ("partial", 1, set()))
        self.assertEqual(sum("/visits" in p for p in self.fake.requests), 1)  # does not insist
        self.assertIsNone(daily_summary(self.con, QUERY, self.fake.day)["visits_7d"])

    def test_more_than_100_offers(self):
        self.fake.sellers = lambda pid, d: 230
        self.assertEqual(len(Client().offers("MCOx")), 231)

    def test_excluded_product_does_not_return(self):
        self.run_collect()
        excluded = self.first_product()
        with self.con:
            self.con.execute("UPDATE panel SET active=0 WHERE product_id=?", (excluded,))
        self.run_collect(refill=True)
        active = [r[0] for r in self.con.execute("SELECT product_id FROM panel WHERE active=1")]
        self.assertEqual(len(active), 10)
        self.assertNotIn(excluded, active)


class Indicators(Base):
    def two_weeks(self, start=date(2027, 2, 10)):
        self.run_collect(start)
        self.run_collect(start + timedelta(days=7))
        return daily_summary(self.con, QUERY, start + timedelta(days=7))

    def signal_on(self, day):
        return self.two_weeks(day - timedelta(days=7))["signal"]

    def test_saturating(self):
        change = date(2027, 2, 17)
        self.fake.sellers = lambda pid, d: 5 if d >= change else 4
        self.fake.price = lambda pid, d: 90000 if d >= change else 100000
        row = self.two_weeks()
        self.assertEqual(row["sellers_change_7d_pct"], 25.0)
        self.assertLess(row["price_change_7d_pct"], -9)
        self.assertEqual(row["signal"], "saturating")

    def test_investigate(self):
        # On the 17th: current week = 8th to 14th; previous week = 1st to 7th
        self.fake.visits = lambda d: 15 if d >= date(2027, 2, 8) else 10
        row = self.two_weeks()
        self.assertEqual(row["visits_change_7d_pct"], 50.0)
        self.assertEqual(row["visits_7d"], 15 * 7 * 3 * 10)
        self.assertEqual(row["signal"], "investigate")

    def test_holiday_season_blocks_signals(self):
        row = self.two_weeks(date(2026, 12, 22))
        self.assertEqual((row["season"], row["signal"]), ("holiday", "holiday_do_not_decide"))
        # First day without holiday data: January 23
        self.assertEqual(self.signal_on(date(2027, 1, 22)), "holiday_do_not_decide")
        self.assertEqual(self.signal_on(date(2027, 1, 23)), "neutral")
        self.assertEqual(config.season(date(2027, 1, 6)), "holiday")
        self.assertEqual(config.season(date(2027, 1, 7)), "regular")

    def test_incomplete_reading_does_not_distort_change(self):
        self.run_collect(date(2027, 2, 10))
        self.fake.failures = {f"{self.first_product()}/items": [500] * 4}
        self.run_collect(date(2027, 2, 17))
        row = daily_summary(self.con, QUERY, date(2027, 2, 17))
        self.assertEqual(row["products_read"], 9)
        self.assertEqual(row["sellers_change_7d_pct"], 0.0)

    def test_trend_position(self):
        keywords = [(1, "brocas"), (2, "maletas moto"), (3, "Juegos de brócas")]
        self.assertEqual(trend_position("juego de brocas", keywords), 3)
        self.assertEqual(trend_position("maleta lateral moto", keywords), 2)
        self.assertEqual(trend_position("morral antirrobo", keywords), "not_listed")
        self.assertIsNone(trend_position("morral antirrobo", []))


class Commands(Base):
    def run_cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            return cli.main(list(args)), out.getvalue()

    def test_full_flow(self):
        self.assertEqual(self.run_cli("probe")[0], 0)
        self.assertEqual(self.run_cli("collect")[0], 0)
        with open(config.DATA_DIR / "summary.csv", encoding="utf-8-sig") as f:
            self.assertEqual(len(list(csv.DictReader(f))), 10)
        self.assertNotIn("SECRET", (config.DATA_DIR / "radar.log").read_text())

    def test_exit_codes(self):
        self.fake.blocked = {"/products"}
        self.assertEqual(self.run_cli("probe")[0], 1)
        self.assertEqual(self.run_cli("collect")[0], 1)
        with mock.patch.dict(os.environ, MELI_CLIENT_ID=""), mock.patch.object(config, "load_env"):
            self.assertEqual(self.run_cli("collect")[0], 2)


if __name__ == "__main__":
    unittest.main()
