import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import importlib.util
import sqlite3
import columns
from unittest.mock import patch

import backup
import explore
import vault


class Recovery(unittest.TestCase):
    def test_projection(self):
        from datetime import date,timedelta
        from storage_report import inventory
        today=date(2026,6,30)
        files=[]
        for i in range(1,29):
            day=today-timedelta(days=i)
            folder=day.strftime("%Y%m%d")+"0"*12+"-"+"a"*32
            files.extend(dict(Path=folder+"/"+k,Size=10) for k in vault.FILES+(vault.MARK,))
        self.assertIsNone(inventory(files[:-1],today)["forecast"])
        self.assertEqual(inventory(files,today)["forecast"]["1"],40*365)

    @unittest.skipUnless(importlib.util.find_spec("duckdb"),"DuckDB required for column tests")
    def test_parquet(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(columns.SELECT,{"test":
                """'X',code,period,rev,value,'%',url,NULL,'utc',NULL,NULL,NULL,NULL,NULL,NULL,NULL"""},clear=True):
            root=Path(tmp)
            original=root/"original.sqlite"
            updated=root/"updated.sqlite"
            a,b=root/"base",root/"changes"
            db=sqlite3.connect(original)
            db.execute("CREATE TABLE test(code,period,rev,value REAL,url)")
            db.execute("INSERT INTO test VALUES ('A','2000',1,NULL,'url')")
            db.commit()
            db.close()
            self.assertEqual(columns.build(original,a),1)
            updated.write_bytes(original.read_bytes())
            self.assertEqual(columns.build(updated,b,original),0)
            db=sqlite3.connect(updated)
            db.execute("INSERT INTO test VALUES ('A','2000',2,-0.7,'url')")
            db.commit()
            db.close()
            self.assertEqual(columns.build(updated,b,original),1)
            self.assertEqual(columns.audit(updated,[a,b]),2)
            self.assertEqual(columns.query([a,b],"X","A","2000","2000")[0][2],-0.7)
            with self.assertRaises(ValueError):
                columns.build(original,b,updated)

    def test_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            a,b,c=[Path(tmp)/name for name in "abc"]
            a.write_bytes(b"a"*8192)
            for body in [b"b"*4096,b"a"*8192,b"a"*8192+b"x"*4096]:
                b.write_bytes(body)
                stream=io.BytesIO()
                vault.changes(a,b,stream)
                stream.seek(0)
                vault.apply(a,c,stream,len(body))
                self.assertEqual(c.read_bytes(),body)
            for bad in (stream.getvalue()[:-1],stream.getvalue()*2):
                with self.assertRaises(ValueError):
                    vault.apply(a,c,io.BytesIO(bad),len(body))

    def test_bad_reference(self):
        v="1"*20+"-"+"a"*32
        m=dict(version=v,format=1,depth=1,base=v,hashes=dict.fromkeys(vault.FILES),
               digest=dict.fromkeys(vault.snapshot.FILES+vault.snapshot.desk.FILES))
        with self.assertRaises(ValueError):
            vault.validate(m,v)

    def test_lightweight(self):
        payload=b"fresh"
        data=dict(version="v",date="day",explorer_sha256=hashlib.sha256(payload).hexdigest())
        packet=json.dumps(data)
        gate=dict(status="ready",version="v",date="day",sha256=hashlib.sha256(packet.encode()).hexdigest())
        def fetch(op,remote,*args):
            self.assertTrue(remote.startswith("economy:editorial/"))
            if op=="cat":
                return json.dumps(gate) if remote.endswith("status.txt") else packet
            Path(args[0]).write_bytes(payload)
        with tempfile.TemporaryDirectory() as tmp,patch("snapshot.rclone",side_effect=fetch):
            root=Path(tmp)
            self.assertEqual(backup.lightweight(root),1)
            self.assertEqual(backup.lightweight(root),0)
            self.assertFalse((root/"DB").exists())
            gate["sha256"]="bad"
            with self.assertRaises(ValueError):
                backup.lightweight(root)
            self.assertEqual((root/"Reports"/explore.LATEST).read_bytes(),payload)
