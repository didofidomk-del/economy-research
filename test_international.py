import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import international as intl


def sample():
    return dict(STATUS=200, PARAMETER=dict(DB='FM08'), NEXTPOSITION=None,
                RESULTSET=[dict(SERIES_CODE=code, UNIT='Yen per U.S. Dollar', FREQUENCY='DAILY',
                                VALUES=dict(SURVEY_DATES=[20010101, 20010102], VALUES=[None, 1]))
                           for code in intl.BANK['FM08'].split(',')])


class International(unittest.TestCase):
    def test_key_inventory(self):
        import series_keys
        data = b'DATAFLOW,COUNTRY,INDEX_TYPE,COICOP_1999,TYPE_OF_TRANSFORMATION,FREQUENCY\n'
        for c in (b'KOR', b'USA', b'JPN'):
            data += b'IMF.STA:CPI(5.0.0),' + c + b',CPI,_T,YOY_PCH_PA_PT,M\n'
        self.assertEqual(len(series_keys.keys('CPI', data)), 3)
        with self.assertRaises(ValueError):
            series_keys.keys('CPI', data + data.splitlines()[-1])

    def setUp(self):
        bank = patch.dict(intl.BANK, FM08='FXERD01,FXERD04')
        bank.start()
        self.addCleanup(bank.stop)

    def test_pages(self):
        first, last = sample(), sample()
        first['RESULTSET'] = first['RESULTSET'][:1]
        last['RESULTSET'] = last['RESULTSET'][1:]
        first['PARAMETER']['STARTPOSITION'] = 1
        last['PARAMETER']['STARTPOSITION'] = 2
        first['NEXTPOSITION'] = 2
        with patch.object(intl.time, 'sleep'), patch.object(intl.provider_catalog, 'download',
                side_effect=[json.dumps(first), json.dumps(last)]):
            self.assertEqual(len(intl.parse('FM08', intl.fetch('FM08'))), 4)
        first['NEXTPOSITION'] = 1
        with patch.object(intl.time, 'sleep'), patch.object(intl.provider_catalog, 'download',
                return_value=json.dumps(first)), self.assertRaises(ValueError):
            intl.fetch('FM08')

    def test_vintage_change(self):
        before = [('s','2001',1,'estimate_or_forecast','%','2000')]
        after = [('s','2001',1,'observed','%','2001')]
        with patch.object(intl, 'parse', side_effect=[after, after]):
            calls = []
            result = intl.update('WEO', before, lambda k, start: calls.append(start), '2001')
            self.assertEqual(result, after)
            self.assertEqual(calls, ['2001', None])

    def test_window_missing_period(self):
        before = [('s','2001',1,'observed','%',None)]
        with patch.object(intl, 'parse', return_value=[]):
            with self.assertRaises(ValueError):
                intl.update('CLI', before, lambda k, start: None, '2001')

    def test_boundaries(self):
        rows = [('x', str(y), 0, 'observed', '%', None) for y in (2024, 2025, 2029, 2030)]
        self.assertEqual(list(intl.partition(rows)), ['0000', '2025', '2030'])
        self.assertEqual(intl.merge(rows, rows[1:], '2025'), rows)
        with self.assertRaises(ValueError):
            intl.merge(rows, rows[2:], '2025')

    def test_comparison(self):
        before = [('x','2000',0,'observed','%',None), ('x','2001',None,'missing','%',None)]
        after = [('x',str(y),1,'observed','%',None) for y in range(2000,2003)]
        self.assertEqual([r[0] for r in intl.changes(before,after)], ['revision','status','new'])
        with self.assertRaises(ValueError):
            list(intl.changes(before, [('x','2000',0,'observed','yen',None)]))

    def test_missing(self):
        self.assertEqual(intl.parse('FM08', json.dumps(sample()))[0][2:4], (None, 'missing'))

    def test_invalid(self):
        for change in [lambda d: d.update(NEXTPOSITION=2), lambda d: d['RESULTSET'].pop(),
                       lambda d: d['RESULTSET'].append(d['RESULTSET'][0]),
                       lambda d: d['RESULTSET'][0]['VALUES']['VALUES'].pop(),
                       lambda d: d['RESULTSET'][0].update(UNIT='wrong'),
                       lambda d: d['RESULTSET'][0]['VALUES'].update(VALUES=[None, float('inf')])]:
            data = sample()
            change(data)
            with self.assertRaises(ValueError):
                intl.parse('FM08', json.dumps(data))

    def test_outlook(self):
        record = dict(COUNTRY='AAA', INDICATOR='X', FREQUENCY='A', LATEST_ACTUAL_ANNUAL_DATA='2000',
                      OBS_VALUE='1')
        with patch.object(intl, 'records', return_value=[dict(record, TIME_PERIOD=y) for y in ['2000','2001']]):
            self.assertEqual([r[3] for r in intl.sdmx_rows('WEO', b'')], ['observed','estimate_or_forecast'])

    @unittest.skipUnless(importlib.util.find_spec('duckdb'), 'DuckDB required')
    def test_versions(self):
        files = {}

        def storage(action, *args):
            if action == 'cat':
                return files[args[0].split('/')[-1]].decode()
            if action == 'copy':
                for name in args[3::2]:
                    (Path(args[1]) / name).write_bytes(files[name])
            if action == 'lsf':
                return '\n'.join(files)
            if action == 'copyto':
                src, dst = args[:2]
                if src.startswith(intl.REMOTE):
                    Path(dst).write_bytes(files[src.split('/')[-1]])
                else:
                    files[dst.split('/')[-1]] = Path(src).read_bytes()

        data = sample()
        year = intl.datetime.now(intl.UTC).year
        for item in data['RESULTSET']:
            item['VALUES']['SURVEY_DATES'] = [year*10000+101, year*10000+102]
        with patch.object(intl, 'rclone', storage), patch.object(intl, 'TABLES', {}), \
                patch.object(intl, 'BANK', {'FM08': intl.BANK['FM08']}):
            def collect():
                intl.run(lambda k, start: json.dumps(data))
            collect()
            collect()
            self.assertEqual(len(files), 2)
            data['RESULTSET'][0]['VALUES']['VALUES'][1] = 2
            collect()
            self.assertEqual(len(files), 4)
            data['RESULTSET'][0]['VALUES']['SURVEY_DATES'][0] = year*10000+103
            with self.assertRaises(ValueError):
                collect()
            self.assertEqual(len(files), 4)
