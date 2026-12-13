from datetime import date
import unittest
import xml.etree.ElementTree as ET
import re

import charts
import snapshot
import test_fx


class Charts(unittest.TestCase):
    def test_gap_and_flat(self):
        row = {date(2026,1,1): 4, date(2026,3,1): 4}
        text = charts.panel("test", "%", [("A",row)])
        self.assertNotIn('stroke-width="2.4"', text)
        self.assertIn("<td>—</td>", text)
        self.assertEqual(text.count("<circle"), 2)

    def test_chart_roundtrip(self):
        case = test_fx.Collection()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.collect()
        book = case.path / "charts.html"
        data = book.read_bytes()
        for svg in re.findall(b"<svg.*?</svg>", data):
            ET.fromstring(svg)
        self.assertIn(b"<details>", data)
        self.assertIn("charts.html", snapshot.verify(case.path,False))
        book.write_bytes(data+b"x")
        with self.assertRaises(ValueError):
            snapshot.verify(case.path, False)
