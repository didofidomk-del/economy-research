import unittest
import edition
from unittest.mock import patch
from datetime import date
import json


class Latest(unittest.TestCase):
    def setUp(self):
        self.today=date(2026,6,10)
        self.data=dict(version="0"*20+"-"+"a"*32,date="2026-06-10",
                       charts={k:[("2026-06-08",2),("2026-06-09",3)] for k in ("fx","spread")},
                       trade={"2026-05":{}})

    def test_dates(self):
        edition.validate_latest(self.data,self.today)
        with self.assertRaises(ValueError):
            edition.validate_latest(self.data,date(2026,6,11))
        self.data["trade"]={"2026-04":{}}
        with self.assertRaises(ValueError):
            edition.validate_latest(self.data,self.today)

    def test_stale_market(self):
        self.data["charts"]["fx"]=[("2026-06-01",1),("2026-06-02",2)]
        with self.assertRaises(ValueError):
            edition.validate_latest(self.data,self.today)

    @patch("edition.replace_checked")
    def test_publish_order(self,write):
        raw=json.dumps(self.data).encode()
        edition.promote(None,self.data,raw,self.today)
        self.assertEqual([call.args[1] for call in write.call_args_list],
                         ["economy-latest.txt","economy-status.txt"])
        self.assertEqual(json.loads(write.call_args.args[2])["status"],"ready")
        write.reset_mock()
        write.side_effect=ValueError
        with self.assertRaises(ValueError):
            edition.promote(None,self.data,raw,self.today)
        self.assertEqual(write.call_count,1)


class Proof(unittest.TestCase):
    def test_provenance(self):
        row=["MOTIR","exports","수출","2026-05",10,"억 달러","https://www.motir.go.kr/test",1,"2026-06-01"]
        self.assertEqual(edition.trade_metadata([row])["2026-05"]["unit"],"억 달러")
        for idx in (5,6,8):
            bad=row.copy()
            bad[idx]=""
            with self.assertRaises(ValueError):
                edition.trade_metadata([bad])

    def test_check(self):
        page=["title","lead","fx",[["heading","text"]],"note","source","https://example.org"]
        issue={"version":"v","editions":{"Daily":[page]}}
        edition.check(issue,"v")
        with self.assertRaises(ValueError):
            edition.check(issue,"old")
        page[-1]="file:///invalid"
        with self.assertRaises(ValueError):
            edition.check(issue,"v")

    def test_path(self):
        with self.assertRaises(ValueError):
            edition.check({"version":"v","editions":{"../invalid":[]}},"v")
