import json
import sqlite3
import unittest

import korea


class Archive(unittest.TestCase):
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
