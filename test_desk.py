import sqlite3
import unittest
from contextlib import closing

import desk
import sources
from datetime import date


class DeskTests(unittest.TestCase):
    def test_revisions(self):
        with closing(sqlite3.connect(":memory:")) as db:
            for value in (1,1,2,1):
                row = sources.record("ORG","code","label","2025",value,"unit","https://example.org")
                desk.save(db,"economic",[row],"time")
            self.assertEqual(db.execute("SELECT value,revision FROM economic ORDER BY revision").fetchall(),
                             [(1,1),(2,2),(1,3)])

    def test_no_ministry_request(self):
        urls=[]
        def offline(url):
            urls.append(url)
            raise RuntimeError("offline")
        jobs=list(sources.batches(date(2026,6,10),"sample",offline))
        self.assertTrue(urls)
        self.assertNotIn("MOTIR",[name for name,_,_ in jobs])
        self.assertFalse(any("motir.go.kr" in url for url in urls))

    def test_bad_feed(self):
        self.assertFalse(list(sources.feed(lambda _:b"<rss><item><title>x</title><link>javascript:x</link></item></rss>","BBC")))
        with self.assertRaises(ValueError):
            sources.xml(b'<!DOCTYPE x [<!ENTITY a "a">]><x/>')

    def test_roc(self):
        self.assertEqual(sources.roc("11302"),"2024-02")
        self.assertEqual(sources.roc("1130229"),"2024-02-29")
