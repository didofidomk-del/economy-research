import unittest
from datetime import date
from unittest.mock import patch

import prices as p


class PriceHistory(unittest.TestCase):
    def test_cn(self):
        _,cid,indicator,*_=p.TABLES[-1]
        r=dict(catalogid=cid,_id=indicator,da="000000000000",value="98.7",
               i_showname="工业生产者出厂价格指数 (上年同月=100) ")
        def post(query):
            self.assertEqual(query["indicatorIds"],[indicator])
            return dict(success=True,data=[dict(code="200101MM",values=[r])])
        def run():
            return list(p.china("CN_PPI","200101",post))
        self.assertEqual(run()[0][1],-1.3)
        r["da"]="110000000000"
        with self.assertRaises(ValueError):
            run()

    def test_months(self):
        end=date(2022,3,1)
        rows=[("202201",0,"url"),("202202",1,"url"),("202203",-1,"url")]
        self.assertEqual(len(p.validated("TW_PPI",rows,end)),3)
        for bad in [rows[1:],rows[:-1],rows[::2],rows+rows,rows[:2]+[("202203",float("nan"),"url")]]:
            with self.assertRaises(ValueError):
                p.validated("TW_PPI",bad,end)

    def test_preserve_revision(self):
        old={k:{date(2022,1,1):(1,0,"first"),date(2022,2,1):(1,2,"second")} for k in p.FIRST}
        rows=[(k,d,v,u) for k in old for d,(_,v,u) in old[k].items()]
        import sqlite3
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE asia(series,start,revision,value,unit,source,released_at,collected_at)")
        with patch.object(p,"FIRST",{"TW_PPI":"202201"}), patch.object(
                p,"taiwan",return_value=[("202201",1,"table"),("202202",2,"table")]):
            p.apply(db,old,rows,False)
        self.assertEqual(db.execute("SELECT revision,value FROM asia").fetchall(),[(2,1)])
