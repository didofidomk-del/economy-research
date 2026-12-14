import hashlib
import json
import unittest
from datetime import datetime,UTC
import schedule_guard as guard


class Scheduled(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,6,7,22,35,tzinfo=UTC)
        self.version="20260607222500000000-"+"a"*32

    def files(self,version=None):
        version=version or self.version
        data=dict(version=version,date="2026-06-08",long_term={"fx":1},external=[1]*5,
                  explorer_sha256=hashlib.sha256(b"html").hexdigest(),
                  charts={k:[("2026-06-04",1),("2026-06-05",2)] for k in ("fx","spread")})
        packet=json.dumps(data).encode()
        gate=dict(status="ready",version=version,date=data["date"],
                  sha256=hashlib.sha256(packet).hexdigest())
        return {"economy-status.txt":json.dumps(gate).encode(),"economy-latest.txt":packet,
                "economy-explorer.html":b"html"}

    def test_skip_only_complete(self):
        self.assertTrue(guard.complete(self.now,self.files().__getitem__))
        for k,v in [("economy-status.txt",b'{"status":"pending"}'),
                    ("economy-latest.txt",b'damaged'),("economy-explorer.html",b'damaged')]:
            files=self.files()
            files[k]=v
            self.assertFalse(guard.complete(self.now,files.__getitem__))

    def test_manual_early_and_future(self):
        for stamp in ["20260607215600000000","20260607225500000000"]:
            files=self.files(stamp+self.version[20:])
            self.assertFalse(guard.complete(self.now,files.__getitem__))

    def test_changed_during_read(self):
        files=self.files()
        def read(name):
            if name=="economy-explorer.html":
                files["economy-status.txt"]=b'{"status":"pending"}'
            return files[name]
        self.assertFalse(guard.complete(self.now,read))
