import sqlite3
import unittest
from datetime import date
from unittest.mock import Mock

import asia


def fixture(url):
    months = ["September", "October", "November"]
    if url == asia.CN:
        return "".join(f'<a title="{prefix} {month} 2025" href="./202512/t20251201_{n}{i}.html"></a>'
                       for n, prefix in enumerate(list(asia.TITLE)[:2]) for i, month in enumerate(months))
    if url == asia.TW:
        return "".join(f'<a href="News_Content.aspx?n=2317&s={i}" title="The Price Indices for {m} 2025"></a>'
                       for i,m in enumerate(months))
    if url.startswith(asia.CN):
        code = url.split("_")[-1]
        label = "Consumer Price Index (CPI)" if code[0]=="0" else "producer price index for industrial products (PPI)"
        return f"In {months[int(code[1])]} 2025, China’s {label} decreased by 1.2% year on year."
    return (f"The CPI in {months[int(url[-1])]} 2025 increased 1.5% from the preceding month, "
            "and decreased 0.25% compared with the same month of 2024. The PPI fell 1.1% "
            "from the preceding month, and increased 2.00% compared with the same month of 2024.")


class ReleaseTests(unittest.TestCase):
    def test_directions_and_revisions(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        get = Mock(side_effect=fixture)
        today = date(2025,12,20)
        data = asia.collect(db, today, get)
        self.assertEqual(get.call_count, 11)
        self.assertEqual(data["TW_CPI"]["yoy_pct"], -0.25)
        self.assertEqual(data["TW_PPI"]["yoy_pct"], 2)
        self.assertEqual(data["CN_PPI"]["yoy_pct"], -1.2)
        asia.collect(db, today, fixture)
        def revised(url):
            return fixture(url).replace("2.00%", "2.30%") if url.endswith("s=2") else fixture(url)
        self.assertEqual(asia.collect(db,today,revised)["TW_PPI"]["change_pp"], 0.3)
        self.assertEqual(db.execute("SELECT count(*) FROM asia").fetchone()[0], 13)

    def test_wrong_period_or_no_yearly_rate(self):
        body = fixture("s=2")
        for changed in [body.replace("November", "October"), body.replace("2024", "2023"),
                        body.replace("compared with", "unrelated")]:
            with self.assertRaises(ValueError):
                asia.parse(changed, "TW_CPI", date(2025,11,1))

    def test_foreign_domain_rejected(self):
        index = asia.Index(asia.CN)
        index.feed(fixture(asia.CN).replace("./", "https://example.org/"))
        self.assertFalse(index.links)
