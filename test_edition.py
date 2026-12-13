import unittest
import edition
from unittest.mock import patch
from datetime import date
import json


class Latest(unittest.TestCase):
    def test_monthly_history(self):
        points={f"{i}-03":i-2000 for i in range(2019,2027)}
        points["2026-03"]=1000
        points["2024-04"]=900
        stats=edition.baseline(points,"2026-03",5,True)
        self.assertEqual((stats["median"],stats["count"],stats["maximum"]),(23,5,25))
        del points["2023-03"]
        self.assertIsNone(edition.baseline(points,"2026-03",5,True))

    def test_market_baseline(self):
        from datetime import timedelta
        end=date(2024,2,29)
        points={str(end-timedelta(days=i)):i for i in range(370)}
        stats=edition.baseline(points,str(end),1)
        self.assertEqual(stats["minimum"],1)
        self.assertEqual(stats["first"],"2023-02-28")
        self.assertIsNone(edition.baseline(points,str(end),5))

    def test_mixed_snapshots(self):
        with self.assertRaises(ValueError):
            edition.enrich(self.data,{"version":"other","asof":str(self.today)})

    def setUp(self):
        self.today=date(2026,6,10)
        self.data=dict(version="0"*20+"-"+"a"*32,date="2026-06-10",
                       charts={k:[("2026-06-08",2),("2026-06-09",3)] for k in ("fx","spread")})

    def test_dates(self):
        edition.validate_latest(self.data,self.today)
        with self.assertRaises(ValueError):
            edition.validate_latest(self.data,date(2026,6,11))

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
    def test_external_indicators(self):
        rows=[("ECOS","code","수출금액지수","2026-05",101,"2020=100","https://example.org"),
              ("MOTIR","exports","수출","2026-05",5,"억 달러","https://example.org")]
        result=edition.external_indicators(rows)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["unit"],"2020=100")
        self.assertEqual(result[0]["period"],"2026-05")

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
