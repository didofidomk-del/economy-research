import sqlite3
import unittest
from datetime import date

import fred_audit as audit


class FredAudit(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE rates(series,day,value,revision,source,unit,collected_at)")
        for day,v,r in [(3,1,1),(3,2,2),(8,3,1)]:
            self.db.execute("INSERT INTO rates VALUES(?,?,?,?,?,?,?)",
                ("DEXKOUS",f"2020-01-{day:02}",v,r,audit.fx.FRED,"KRW/USD","now"))
        self.body="DATE,DEXKOUS\n2020-01-03,2\n2020-01-06,.\n2020-01-08,3\n"

    def check_body(self,body):
        return audit.compare(self.db,"DEXKOUS",body,date(2020,1,9))

    def test_gaps_and_latest(self):
        summary,gaps,rows=self.check_body(self.body)
        self.assertEqual(summary[4:8],(2,1,1,1))
        self.assertEqual([g[1].day for g in gaps],[6,7])
        self.assertEqual(rows[0][2],2)

    def test_reject_changes(self):
        for body in [self.body.replace(",2",",1"),self.body+"2020-01-08,3\n",
                     self.body.replace(",3",","),self.body.replace(",.",",4")]:
            with self.assertRaises(ValueError):
                self.check_body(body)
