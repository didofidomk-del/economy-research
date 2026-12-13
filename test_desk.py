import sqlite3
import unittest
from contextlib import closing

import desk
import sources
import trade
import trade_cache


class DeskTests(unittest.TestCase):
    def test_revisions(self):
        with closing(sqlite3.connect(":memory:")) as db:
            for value in (1,1,2,1):
                row = sources.record("ORG","code","label","2025",value,"unit","https://example.org")
                desk.save(db,"economic",[row],"time")
            self.assertEqual(db.execute("SELECT value,revision FROM economic ORDER BY revision").fetchall(),
                             [(1,1),(2,2),(1,3)])

    def test_trade(self):
        month = trade.date(2025,5,1)
        article = ("2025년5월수출입동향 등록일2025-06-01 총괄 5월수출은2%증가한100억달러,"
                   "수입은3%감소한110억달러,무역수지는10억달러적자를기록")
        for group in trade.GROUPS:
            article += group + ("총수출액" if group==trade.GROUPS[-1] else "")
            article += "2(△1%)"*len(group.split())
        _, values = trade.parse(article,month)
        self.assertEqual(len(values),23)
        self.assertEqual(values["balance"][1],-10)
        self.assertEqual(values["imports"][2],-3)
        self.assertEqual(values["자동차"][2],-1)
        pages = {trade.INDEX:'<a href="/kor/article/ATCL3f49a5a8c/1/view">2025년5월수출입동향</a>',
                 trade.ROOT+"/1/view?pageIndex=1":article}
        self.assertEqual(len(trade_cache.validate(pages,trade.date(2025,6,10))),23)
        with self.assertRaises(ValueError):
            trade_cache.validate(pages,trade.date(2025,7,10))
        with self.assertRaises(ValueError):
            trade.parse(article.replace("적자","흑자"),month)

    def test_bad_feed(self):
        self.assertFalse(list(sources.feed(lambda _:b"<rss><item><title>x</title><link>javascript:x</link></item></rss>","BBC")))
        with self.assertRaises(ValueError):
            sources.xml(b'<!DOCTYPE x [<!ENTITY a "a">]><x/>')

    def test_roc(self):
        self.assertEqual(sources.roc("11302"),"2024-02")
        self.assertEqual(sources.roc("1130229"),"2024-02-29")
