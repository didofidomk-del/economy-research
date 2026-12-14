import unittest
import flow_inventory as h


class Inventory(unittest.TestCase):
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
