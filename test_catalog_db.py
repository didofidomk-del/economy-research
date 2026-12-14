import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import catalog_db as c


@unittest.skipUnless(importlib.util.find_spec('duckdb'), 'DuckDB required')
class Catalog(unittest.TestCase):
    def test_search_and_integrity(self):
        with tempfile.TemporaryDirectory() as t, c.columns.connect() as db, \
                patch.object(c.catalog, 'FLOW', {'IMF': 'test'}), patch.object(c.catalog, 'DATABASES', ['EX']):
            folder = Path(t)
            src = folder / 'sample.zip'
            for n in (1, 2):
                with zipfile.ZipFile(src, 'w') as z:
                    z.writestr('counts.json', json.dumps(dict(created='2000-01-01T00:00:00+00:00',
                               counts={'IMF': n, 'BOJ.EX': 1})))
                    z.writestr('dataflows.csv', 'header\nIMF,A,XY,1,Index,test\n')
                    z.writestr('BOJ-series.csv', 'header\nEX,AB,Index,u,DAILY,1,2,3,' + c.catalog.BOJ + 'EX\n')
                if n == 2:
                    with self.assertRaises(ValueError):
                        c.build(db, src, folder)
                    continue
                name, path = c.build(db, src, folder)
                self.assertRegex(name, c.PATTERN)
                out = folder / 'out.csv'
                c.search(db, path, ['boj', 'INDEX'], out)
                with out.open(encoding='utf-8-sig') as f:
                    rows = list(csv.reader(f))
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[1][:4], ['BOJ','EX','계열','AB'])
