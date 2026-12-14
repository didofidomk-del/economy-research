import json
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import boj_pilot as p
import international as intl


class Pilot(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('duckdb'), 'DuckDB required')
    def test_limited_pass_then_resume(self):
        catalog = '0'*20 + '-' + p.digest(b'catalog') + '.parquet'
        files = {}
        def remote(action, src, *args):
            if action == 'lsf':
                return catalog if src == p.catalog_db.REMOTE else '\n'.join(files)
            if action == 'mkdir':
                return
            dest = Path(args[0])
            if action == 'copy':
                dest.mkdir()
                for name, data in files.items():
                    (dest/name).write_bytes(data)
            elif src.startswith(p.catalog_db.REMOTE):
                dest.write_bytes(b'catalog')
            elif src.startswith(p.REMOTE):
                dest.write_bytes(files[src.split('/')[-1]])
            else:
                files[Path(src).name] = Path(src).read_bytes()

        calls = []
        def download(address):
            code = address.split('&code=')[1].split('&')[0]
            calls.append(code)
            return json.dumps(dict(STATUS=200,PARAMETER=dict(DB='A',STARTPOSITION=1),NEXTPOSITION=None,
                RESULTSET=[dict(SERIES_CODE=code,UNIT='u',FREQUENCY='ANNUAL',
                                VALUES=dict(SURVEY_DATES=[2000],VALUES=[1]))]))
        jobs = [('ANNUAL','A',{code:'u'},1) for code in ('X','Y')]
        with patch.object(p,'plan',return_value=jobs), patch.object(p,'rclone',remote), \
                patch.object(intl.time,'sleep'), patch.object(intl.provider_catalog,'download',download):
            self.assertFalse(p.run(1))
            self.assertEqual(calls,['X'])
            self.assertTrue(p.run(1))
            self.assertTrue(p.run(1))
            self.assertEqual(calls,['X','Y'])

    def test_periods(self):
        self.assertEqual(p.ordinal('QUARTERLY','200101') - p.ordinal('QUARTERLY','200004'), 1)
        with self.assertRaises(ValueError):
            p.ordinal('SEMIANNUAL(SEP)','200003')

    def test_limit_on_pages_and_failures(self):
        page = dict(STATUS=200,PARAMETER=dict(DB='A',STARTPOSITION=1),NEXTPOSITION=2,
                    RESULTSET=[dict(SERIES_CODE='X',UNIT='u',FREQUENCY='ANNUAL',
                                    VALUES=dict(SURVEY_DATES=[2000],VALUES=[0]))])
        with patch.object(intl.time,'sleep'), patch.object(intl.provider_catalog,'download',
                return_value=json.dumps(page)) as get:
            with self.assertRaises(p.CallLimit):
                p.collect('ANNUAL','A',{'X':'u','Y':'u'},p.BankBudget(1))
            self.assertEqual(get.call_count,1)
            budget=p.BankBudget(1)
            get.side_effect=TimeoutError()
            with self.assertRaises(TimeoutError):
                budget.get('example')
            with self.assertRaises(p.CallLimit):
                budget.get('example')

    def test_resume_and_corruption(self):
        files = {}
        def remote(action, src, dest, *args):
            if src.startswith(p.REMOTE):
                Path(dest).write_bytes(files[src.split('/')[-1]])
            else:
                files[Path(src).name]=Path(src).read_bytes()
        def create():
            out=p.io.BytesIO()
            with p.zipfile.ZipFile(out,'w') as z:
                z.writestr('rows.parquet',b'example')
                z.writestr('meta.json',json.dumps({'sha256':p.digest(b'example')}))
            return out.getvalue()
        with tempfile.TemporaryDirectory() as tmp, patch.object(p,'rclone',remote):
            key='a'*64
            first=p.checkpoint(Path(tmp),key,files,create)
            other=Path(tmp)/'again'
            other.mkdir()
            (Path(tmp)/'bad').mkdir()
            self.assertEqual(first,p.checkpoint(other,key,files,self.fail))
            files[next(iter(files))]=b'broken'
            with self.assertRaises(ValueError):
                p.checkpoint(Path(tmp)/'bad',key,files,self.fail)
