import json
import sqlite3
import unittest
from datetime import date
import macro

TODAY = date(2026, 1, 13)


def fixture(url):
    for code, spec in macro.SERIES.items():
        if "/" not in code and url == macro.source(code):
            dates = ["2024-12-01", "2025-11-01", "2025-12-01"] if spec.step == 1 else ["2025-07-01", "2025-10-01"]
            return "observation_date," + code + "\n" + "\n".join(f"{d},{i+4}" for i,d in enumerate(dates))
        table, *items = code.split("/")
        if "/" + table + "/" in url:
            dates = ["202412", "202511", "202512"] if spec.step == 1 else ["2025Q3", "2025Q4"]
            rows = [dict(STAT_CODE=table, ITEM_CODE1=items[0], ITEM_CODE2=items[1] if len(items)>1 else None,
                         UNIT_NAME=spec.unit, TIME=d, DATA_VALUE=str(i+4)) for i,d in enumerate(dates)]
            return json.dumps(dict(StatisticSearch=dict(list_total_count=len(rows), row=rows)))


class Macro(unittest.TestCase):
    def test_exact_period_and_revision(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        info = macro.collect(db, TODAY, "private", False, fixture)
        self.assertEqual(info["UNRATE"]["change"], 1)
        self.assertEqual(info["CPIAUCNS"]["change"], 50)
        self.assertEqual(info["GDPC1"]["change"], 25)
        self.assertEqual(info["GDPC1"]["base_period"], "2025Q3")
        def revised(url):
            data = fixture(url)
            return data.replace("2024-12-01,4", "2024-12-01,5") if url.endswith("CPIAUCNS") else data
        for _ in range(2):
            self.assertEqual(macro.collect(db, TODAY, "private", False, revised)["CPIAUCNS"]["change"], 20)
        self.assertEqual(db.execute("SELECT count(*) FROM macro WHERE revision=2").fetchone()[0], 1)

    def test_missing_period(self):
        values = {date(2024,11,1): 100, date(2025,12,1): 110}
        item = macro.summarize(values, macro.SERIES["CPIAUCNS"], TODAY)
        self.assertIsNone(item["change"])
        self.assertFalse(item["stale"])
        self.assertTrue(macro.summarize(values, macro.SERIES["CPIAUCNS"], date(2026,3,1))["stale"])

    def test_wrong_adjustment(self):
        def wrong(url):
            return fixture(url).replace("I28B", "I28A")
        code = "901Y027/I61BC/I28B"
        with self.assertRaises(ValueError):
            list(macro.observations(code, macro.SERIES[code], TODAY, "private", False, wrong))
