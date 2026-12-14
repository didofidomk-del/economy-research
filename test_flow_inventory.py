import unittest
from unittest.mock import patch
import flow_inventory as h


class Inventory(unittest.TestCase):
    def test_error_labels_and_rate_limit(self):
        with patch.object(h.time,'sleep'), patch.object(h.subprocess,'run') as run:
            for code, status, label in [(22,b'404','HTTP 404'),(63,b'200','응답 크기 상한 초과')]:
                run.return_value=h.subprocess.CompletedProcess([],code,b'sensitive'+status)
                with self.assertRaises(h.QueryIssue) as error:
                    h.fetch('example',True)
                self.assertEqual(str(error.exception),label)
            run.return_value=h.subprocess.CompletedProcess([],22,b'429')
            with self.assertRaises(h.subprocess.CalledProcessError):
                h.fetch('example',True)
            run.return_value=h.subprocess.CompletedProcess([],28,b'000')
            with self.assertRaisesRegex(h.QueryIssue,'시간 초과'):
                h.fetch('example',True)
            with self.assertRaises(h.subprocess.CalledProcessError):
                h.fetch('example',False)

    def test_restore_structure_requires_matching_version(self):
        job = ['OECD','',['A','OLD','1'],['A','D','1']]
        other = ['OECD','',['A','NEW','1'],['A','D','1']]
        index = h.previous_structures([job,other],{0:'prior'})
        self.assertEqual(index[h.urls(other)[0]],0)
        raw = h.io.BytesIO()
        with h.zipfile.ZipFile(raw,'w') as z:
            z.writestr('meta.json',h.json.dumps(dict(job=job,sources=h.urls(job),dimensions=['AREA'])))
        with h.tempfile.TemporaryDirectory() as tmp, patch.object(h,'rclone'):
            path=h.Path(tmp)
            (path/'prior.zip').write_bytes(raw.getvalue())
            name=h.digest(raw.getvalue())+'.zip'
            self.assertEqual(h.restore_dimensions(path,'remote',name,job),['AREA'])
            with self.assertRaises(ValueError):
                h.restore_dimensions(path,'remote',name,other)
        other[3][2]='2'
        self.assertNotIn(h.urls(other)[0],index)

    def test_separate_budgets(self):
        used=h.Counter(OECD=47,BIS=48)
        self.assertFalse(h.eligible(used,'OECD',2,168))
        self.assertTrue(h.eligible(used,'OECD',1,168))
        self.assertFalse(h.eligible(used,'BIS',1,168))
        self.assertTrue(h.eligible(used,'IMF',2,168))
        self.assertFalse(h.eligible(used,'IMF',2,96))

    def test_oecd_restart(self):
        files={}
        def remote(action,*args):
            if action=='lsf':
                return 'oecd.txt' if files else ''
            if action=='copyto':
                files['until']=h.Path(args[0]).read_text()
            if action=='cat':
                return files['until']
        with h.tempfile.TemporaryDirectory() as folder, patch.object(h,'rclone',remote), \
             patch.object(h.time,'time',return_value=1000) as clock:
            self.assertTrue(h.reserve_oecd(h.Path(folder)))
            clock.return_value=6999
            self.assertFalse(h.reserve_oecd(h.Path(folder)))
            clock.return_value=7001
            self.assertTrue(h.reserve_oecd(h.Path(folder)))

    job = ('OECD','','A F 1'.split(),'A D 2'.split())

    def test_source_validation(self):
        ref, url = h.urls(self.job)
        self.assertTrue(ref.endswith('/A/D/2?references=none'))
        self.assertTrue(url.endswith('/A,F,1/?lastNObservations=1'))
        for org, branch in [('IMF','archive'),('OECD','unlisted')]:
            with self.assertRaises(ValueError):
                h.base(org,branch)
        with self.assertRaises(ValueError):
            h.identifiers(['agency','../other','1'])

    def test_csv(self):
        body = b'DATAFLOW,REGION,FREQ,TIME_PERIOD,OBS_VALUE\nA:F(1),X,M,2000-01,1\n'
        dims = ['REGION','FREQ']
        self.assertEqual(h.extract(self.job,dims,body),['X.M'])
        for raw in [body.replace(b'A:F',b'B:F'),body.replace(b'X,M',b',M'),
                    body+body.splitlines()[-1],body.splitlines()[0]]:
            with self.assertRaises(ValueError):
                h.extract(self.job,dims,raw)
        with self.assertRaises(ValueError):
            h.extract(self.job,dims[::-1],body)

    def test_bis(self):
        job = ('BIS','',['X','Y','1'],['X','D','1'])
        self.assertEqual(h.extract(job,['FREQ','AREA'],b'<r><Series AREA="Z" FREQ="M"/></r>'),['M.Z'])
