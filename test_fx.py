import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

import fx


class Collection(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.db = self.path / "fx.sqlite3"
        self.csv = "observation_date,DEXKOUS\n2026-01-01,100\n2026-01-02,.\n2026-01-05,110"
        self.rows = [dict(STAT_CODE="731Y001", ITEM_CODE1="0000001", UNIT_NAME="원",
                          TIME=d, DATA_VALUE="120") for d in ("20260112", "20260113")]

    def collect(self):
        def get(url):
            if url == fx.FRED:
                return self.csv
            if self.rows is None:
                raise TimeoutError
            return json.dumps(dict(StatisticSearch=dict(list_total_count=2, row=self.rows)))
        return fx.update(self.path, "secret-marker", date(2026, 1, 13), get=get)

    def test_gap_and_age(self):
        rates = self.collect()["rates"]
        self.assertEqual(rates["DEXKOUS"]["change_pct"], 10)
        self.assertTrue(rates["DEXKOUS"]["stale"])
        self.assertFalse(rates["731Y001/0000001"]["stale"])

    def test_replay_revision_and_secret(self):
        self.collect()
        self.collect()
        self.csv = self.csv.replace(",100", ",101")
        self.collect()
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM rates").fetchone(), (5,))
            self.assertEqual(db.execute("SELECT value,released_at FROM rates WHERE day='2026-01-01' ORDER BY revision").fetchall(),
                             [(100, None), (101, None)])
        for file in self.path.iterdir():
            self.assertNotIn(b"secret-marker", file.read_bytes())

    def test_rollback(self):
        self.collect()
        before = {p: p.read_bytes() for p in self.path.iterdir()}
        self.csv = self.csv.replace(",110", ",115")
        for self.rows in (None, [], [self.rows[0], self.rows[0]]):
            with self.assertRaises((TimeoutError, ValueError)):
                self.collect()
            self.assertEqual(before, {p: p.read_bytes() for p in self.path.iterdir()})

    def test_invalid_values(self):
        for v in ("NaN", "inf", "-1", "0"):
            with self.assertRaises(ValueError):
                fx.validate([(date.min, v), (date.max, "120")], date.max)

    def test_busy(self):
        self.collect()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                self.collect()
