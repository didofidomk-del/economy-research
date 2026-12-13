import json
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch
import tempfile
from pathlib import Path
import history as h


class History(unittest.TestCase):
    def response(self,**fields):
        row=dict(STAT_CODE="731Y004",ITEM_CODE1="0000001",ITEM_CODE2="0000100",
                 ITEM_NAME2="평균자료",UNIT_NAME="원",TIME="2000",DATA_VALUE="123.45")
        return json.dumps({"StatisticSearch":{"list_total_count":1,"row":[row|fields]}})

    def test_basis(self):
        for fields in [dict(ITEM_CODE2="0000200"),dict(ITEM_NAME2="말일자료"),
                       dict(DATA_VALUE="NaN"),dict(UNIT_NAME="USD"),dict(TIME="2001")]:
            with self.assertRaises(ValueError):
                h.parse_average(self.response(**fields),2000,2000)

    def test_latest(self):
        with closing(sqlite3.connect(":memory:")) as db:
            for v in (1,1,2):
                h.desk.save(db,"economic",h.parse_average(self.response(DATA_VALUE=v),2000,2000),"stamp")
            rows=h.annual_rows(db,2000,2000)
            self.assertEqual((rows[0][1],rows[0][3]),(2,2))
            with self.assertRaises(ValueError):
                h.annual_rows(db,1999,2000)

    def test_wdi(self):
        code=next(iter(h.sources.WDI))
        rows=[dict(countryiso3code=k,date="1960",indicator={"id":code},value=0)
              for k in h.sources.COUNTRIES]
        rows[0]["value"]=None
        def read(url):
            return json.dumps([dict(total=len(rows),pages=1),rows])
        self.assertEqual(len(list(h.wdi(code,1960,read))),len(rows)-1)
        rows[0]=rows[1]
        with self.assertRaises(ValueError):
            list(h.wdi(code,1960,read))

    def test_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            annual=h.parse_average(self.response(),2000,2000)
            with patch("history.averages",return_value=annual),patch("history.wdi",side_effect=ValueError):
                with self.assertRaises(ValueError):
                    h.backfill(folder,"sample",2026)
            with closing(sqlite3.connect(folder/"fx.sqlite3")) as db:
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='economic'").fetchone())
