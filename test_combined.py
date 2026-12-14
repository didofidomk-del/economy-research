import unittest
import combined
import explore


class Combined(unittest.TestCase):
    def test_new_series_summary(self):
        import tempfile
        import csv
        with tempfile.TemporaryDirectory() as tmp:
            path = combined.Path(tmp) / 'diff.csv'
            rows = [('FXERM03','2000-01',None,'missing','yen',None),
                    ('FXERM03','2000-02',1,'observed','yen',None)]
            combined.report(path, 'v1', 'v2', {'FM08': []}, {'FM08': rows})
            with path.open(encoding='utf-8-sig') as f:
                result = list(csv.reader(f))
            self.assertEqual(len(result), 2)
            self.assertEqual(result[1][-2:], ['2','1'])

    def test_actual_only(self):
        data = combined.observed('WEO', [
            ('KOR.LUR.A', '2000', 0, 'observed', '%', '2000'),
            ('KOR.LUR.A', '2001', 1, 'estimate_or_forecast', '%', '2000')])
        self.assertEqual(data['IMF/WEO/KOR.LUR.A']['points'], {'2000': 0})

    def test_missing(self):
        self.assertFalse(combined.observed('FM08', [
            ('FXERD01', '2000-01-01', None, 'missing', 'JPY', None)]))
        self.assertNotEqual(combined.describe('FM08','FXERD01'),combined.describe('FM08','FXERD04'))

    def test_guard(self):
        row = ('KOR.LUR.A', '2001', 1, 'observed', '%', '2000')
        with self.assertRaises(ValueError):
            combined.observed('WEO', [row])

    def test_payload(self):
        sample = dict(data={'a':'</script>'})
        self.assertEqual(combined.payload(explore.render(sample)), sample)
