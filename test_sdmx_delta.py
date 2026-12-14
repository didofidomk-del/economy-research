import unittest
import importlib.util
from unittest.mock import patch
import sdmx_delta as d


class Revisions(unittest.TestCase):
    def setUp(self):
        self.old = {('A','2000'):('1','reported','unit','0',None,None,None,None)}
        self.new = {('A','2000'):('2','reported','unit','0',None,None,None,None),
                    ('A','2001'):(None,'missing','unit','0',None,None,None,None)}
        self.meta = dict(source='test',collected='2026-01-02T00:00:00+00:00',released=None)
        self.blob = d.build(self.old,self.new,'base',self.meta)
        self.args = ('base','test','2026-01-01T00:00:00+00:00',{'A'})

    def test_roundtrip(self):
        data, stamp = d.replay(self.old,self.blob,*self.args)
        self.assertEqual(data,self.new)
        self.assertEqual(self.old['A','2000'][0],'1')
        self.assertIsNone(d.build(data,self.new,'next',self.meta))
        next_meta = dict(self.meta,collected='2026-01-03T00:00:00+00:00')
        fixed = dict(data)
        fixed['A','2001'] = self.old['A','2000']
        second = d.build(data,fixed,d.digest(self.blob),next_meta)
        self.assertEqual(d.replay(data,second,d.digest(self.blob),'test',stamp,{'A'})[0],fixed)

    def test_restore_remote(self):
        name = '00000001-'+d.digest(self.blob)+'.gz'
        def remote(cmd, *args):
            if cmd=='lsf':
                return name
            d.Path(args[1]).write_bytes(payload)
        with d.tempfile.TemporaryDirectory() as tmp, patch.object(d,'rclone',remote):
            args = (d.Path(tmp),'test',('sample','',['A']),'base',self.old,
                    dict(self.meta,collected=self.args[2]))
            payload = self.blob
            self.assertEqual(d.restore(*args)[:3],(self.new,d.digest(payload),1))
            payload += b'broken'
            with self.assertRaises(ValueError):
                d.restore(*args)
            payload = self.blob
            name = name.replace('00000001-','00000002-')
            with self.assertRaises(ValueError):
                d.restore(*args)

    @unittest.skipUnless(importlib.util.find_spec('duckdb'),'requires duckdb')
    def test_refresh_twice(self):
        job = ('POLICY','M.',['M.X'])
        xml = b'<r><DataSet><Series FREQ="M" REF_AREA="X"><Obs TIME_PERIOD="2000-01" OBS_CONF="F" OBS_VALUE="1"/></Series></DataSet></r>'
        latest = xml.replace(b'VALUE="1"',b'VALUE="2"').replace(
            b'</Series>',b'<Obs TIME_PERIOD="2000-02" OBS_CONF="F" OBS_VALUE="3"/></Series>')
        with d.tempfile.TemporaryDirectory() as tmp, d.h.columns.connect() as db:
            folder = d.Path(tmp)
            base = d.h.pack(db,folder,job,xml,self.args[2])
            filename = d.digest(base)+'.zip'
            revisions = {}
            def remote(cmd,*args):
                if cmd=='lsf':
                    return '\n'.join(revisions)
                if cmd=='mkdir':
                    return
                if '--immutable' in args:
                    revisions[d.Path(args[0]).name] = d.Path(args[0]).read_bytes()
                else:
                    data = base if args[0].endswith('.zip') else revisions[d.Path(args[0]).name]
                    d.Path(args[1]).write_bytes(data)
            with patch.object(d,'rclone',remote), patch.object(d.h,'fetch',return_value=latest):
                for _ in range(2):
                    d.refresh(db,folder,job,0,'test',filename)
                self.assertEqual(len(revisions),1)

    def test_reject(self):
        with self.assertRaises(ValueError):
            d.build(self.new,self.old,'base',self.meta)
        for i,bad in enumerate(('wrong','wrong',self.meta['collected'],set())):
            args = list(self.args)
            args[i] = bad
            with self.assertRaises(ValueError):
                d.replay(self.old,self.blob,*args)
        with self.assertRaises(ValueError):
            d.replay({**self.old,('A','1999'):()},self.blob,*self.args)
