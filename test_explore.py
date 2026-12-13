import shutil
import sqlite3
import subprocess
import unittest

import explore


class Explore(unittest.TestCase):
    def test_local_refresh(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        sample={"version":"new","data":dict.fromkeys(range(232),1)}
        with TemporaryDirectory() as tmp,patch("explore.extract",return_value=sample):
            dest=Path(tmp)
            target=dest/explore.LATEST
            target.write_bytes(b"old")
            with patch("os.replace",side_effect=OSError),self.assertRaises(OSError):
                explore.refresh(Path("new"),dest)
            self.assertEqual(target.read_bytes(),b"old")
            explore.refresh(Path("new"),dest)
            self.assertEqual(target.read_bytes(),explore.render(sample))

    def test_latest(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE macro(series,start,value,revision)")
        db.executemany("INSERT INTO macro VALUES('test','2020-04-01',?,?)",[(2,2),(1,1)])
        meta={"rates":{},"indicators":{},"macro":{"test":{}}}
        self.assertEqual(explore.series(db,meta,{},"FRED","test","분기"),{"2020Q2":2})

    @unittest.skipUnless(shutil.which("node"),"Node needed for browser engine tests")
    def test_engine(self):
        tests="""
const a=require("node:assert/strict");
const line=(points,mode="일간")=>({points,mode,unit:"%",label:"샘플"});
const db={asof:"2025-02-02",data:{
 FX_AVG:line({"1980":1,"2025":2},"연간"),
 "KOR.FP.CPI.TOTL.ZG":line({"2024":1,"2025":2},"연간"),
 "USA.FP.CPI.TOTL.ZG":line({"2024":3},"연간"),
 DGS10:line({"2025-01-02":4,"2025-01-03":2,"2025-02-01":7}),
 DGS2:line({"2025-01-02":5,"2025-01-03":1}),
 CN_PPI:line({"2021-12":0,"2022-01":1},"월간"),
 TW_PPI:line({"2022-01":-2},"월간")
}};
a.equal(query(db,examples[0]).rows.length,2);
a.equal(query(db,examples[1]).rows.at(-1)[2],null);
a.equal(query(db,examples[2]).rows[0][3],-1);
a.deepEqual(query(db,examples[3]).rows,[["2022-01",1,-2]]);
a.deepEqual(query(db,"[DGS10] 월평균").rows,[["2025-01",3]]);
a.equal(query(db,"[DGS10] 최근 1개월").rows.length,3);
a.equal(periodRange("최근 1개월","2025-02-01")[0],"2025-01-02");
a.throws(()=>query(db,"[DGS10] [TW_PPI]"));
a.throws(()=>query(db,"미국 국채 9년물"));
a.throws(()=>query(db,"[DGS2] 2024~2020년"));
a.throws(()=>query(db,"[DGS2] 1999년"));
a.throws(()=>query(db,"없는 지표"));
a.ok(csv(query(db,examples[1])).endsWith('"2025","2",""'));
"""
        subprocess.run(["node","-"],input=((explore.ROOT/"query.js").read_text(encoding="utf8")+tests).encode(),
                       timeout=15,check=True)
