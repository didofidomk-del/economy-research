from datetime import date
import io
import json
import sqlite3
import unittest
from unittest.mock import patch
import zipfile

import markets as m


class Markets(unittest.TestCase):
    def test_euro(self):
        data=io.BytesIO()
        with zipfile.ZipFile(data,"w") as archive:
            archive.writestr("eurofxref-hist.csv","Date,USD,CNY,\n2000-01-03,1.5,N/A,\n")
        with patch.object(m.sources,"CURRENCY",["USD","CNY"]):
            rows=list(m.euro(data.getvalue()))
        self.assertEqual([r[1:2]+r[4:6] for r in rows],[("USD",1.5,"USD/EUR")])

    def test_taiwan(self):
        data=dict(stat="OK",fields=["日期","開盤指數","最高指數","最低指數","收盤指數"],
                  data=[[" 88/01/05","900","1,010","850","1,001.50"]])
        def load(month):
            return list(m.taiwan(lambda _:json.dumps(data),date(1999,month,1)))
        self.assertEqual(load(1)[0][3:5],("1999-01-05",1001.5))
        with self.assertRaises(ValueError):
            load(2)
        data["data"][0][-1]="10"
        with self.assertRaises(ValueError):
            load(1)

    def test_missing(self):
        self.assertTrue(m.allowed_gap(("UST","30YEAR"),"2003-01-02"))
        self.assertTrue(m.allowed_gap(("UST","3MONTH"),"2008-12-10"))
        with self.assertRaises(ValueError):
            m.allowed_gap(("UST","30YEAR"),"2006-02-09")

    def test_reconcile(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        m.desk.save(db,"economic",[],"now")
        r=m.sources.record("UST","1YEAR","test","2020-01-02",0,"%","source")
        data={r[:2]:{r[3]:r}}
        self.assertEqual(m.reconcile(db,data,True),1)
        self.assertEqual(m.reconcile(db,data,True),0)
        data[r[:2]][r[3]]=r[:4]+(1,)+r[5:]
        with self.assertRaises(ValueError):
            m.reconcile(db,data,True)

    def test_validation(self):
        k=("ECB","USD")
        r=m.sources.record(*k,"test",m.START[k],1,"USD/EUR","source")
        with patch.object(m,"KEYS",{k}):
            self.assertEqual(m.validate([r],{k:r})[k][r[3]],r)
            for rows in [[],[r,r],[r[:4]+(0,)+r[5:]]]:
                with self.assertRaises(ValueError):
                    m.validate(rows,{k:r})
