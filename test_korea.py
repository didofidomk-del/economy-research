import json
import sqlite3
import unittest

import korea


class Archive(unittest.TestCase):
    def test_gaps(self):
        self.assertEqual(korea.missing(["1999Q4","2000Q2"],"Q"),["2000Q1"])
        self.assertEqual(korea.missing(["1999-11","2000-01"],"M"),["1999-12"])
        self.assertEqual(korea.missing(["1999","2001"],"A"),["2000"])
        self.assertIsNone(korea.missing(["2000-01-01","2000-01-03"],"D"))

    def test_merge(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute(korea.SCHEMA)
        db.execute("CREATE VIEW ecos_current AS SELECT *,raw*1.0/divisor AS value FROM ecos_archive")
        code = "731Y001/0000001"
        korea.store(db,code,{"2000-01-03":"1.25"},"원","now")
        db.execute("CREATE TABLE rates(series,day,value,unit,revision,collected_at,source)")
        for day,v,r in [("03",1,1),("04",2,1),("04",3,2)]:
            db.execute("INSERT INTO rates VALUES(?,?,?,?,?,?,?)",(code,"2000-01-"+day,v,"원",r,"now","url"))
        rows = korea.merged(db,code,"rates","원")
        self.assertEqual([r[0] for r in rows.values()],[1.25,3])

    def test_pages(self):
        def read(url):
            i = int(url.split("/kr/")[1].split("/")[0])
            row = dict(STAT_CODE="T",ITEM_CODE1="a",TIME=str(2000+i),
                       DATA_VALUE="-1",UNIT_NAME="u")
            return json.dumps(dict(StatisticSearch=dict(list_total_count=2,row=[row])))
        spec = ("T/a","A","u",1)
        self.assertEqual(korea.retrieve(spec,"2002","sample",read,1),{"2001":"-1","2002":"-1"})
        with self.assertRaises(ValueError):
            korea.retrieve(spec,"2001","sample",read,1)
        with self.assertRaises(ValueError):
            korea.retrieve(("T/b","A","u",1),"2002","sample",read,1)

    def test_revision(self):
        self.assertEqual(len(korea.SPEC),101)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute(korea.SCHEMA)
        for v in ("1","1","2"):
            korea.store(db,"731Y001/0000001",{"2000-01-03":v},"원","now")
        self.assertEqual(db.execute("SELECT count(*),max(revision) FROM ecos_archive").fetchone(),(2,2))
