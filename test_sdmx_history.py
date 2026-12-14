import unittest
import sdmx_history as h


class History(unittest.TestCase):
    def test_coalescing(self):
        jobs = [('CPI',a+'....',[a+'.code']) for a in ['AAA','BBB','CCC']]
        jobs += [('EER','M...',['a']),('EER','D...XX',['b']),('EER','D...YY',['c'])]
        groups = h.batches(jobs,{1})
        self.assertEqual(groups,[[0,2],[3],[4,5]])
        self.assertEqual(h.selection(jobs,groups[0]),('CPI','AAA+CCC....'))
        self.assertEqual(h.selection(jobs,groups[2]),('EER','D...XX+YY'))
        with self.assertRaises(ValueError):
            h.selection(jobs,[3,4])

    def test_daily_eer_missing(self):
        raw = b'<r><DataSet><Series FREQ="D" EER_TYPE="N" EER_BASKET="B" REF_AREA="X"><Obs TIME_PERIOD="2020-01-01" OBS_VALUE="NaN" OBS_STATUS="H" OBS_CONF="F"/></Series></DataSet></r>'
        row, = h.normalize('EER',['D.N.B.X'],raw)
        self.assertEqual((row[2],row[3],row[6]),(None,'missing','H'))
        with self.assertRaises(ValueError):
            list(h.normalize('EER',['D.N.B.X'],raw.replace(b'"H"',b'"A"')))

    def test_partition(self):
        keys = dict(DSR=['a'], TC=['a'], CLI=['x'], EER=['D.N.B.AT','M.N.B.AT'],
                    CPI=['KOR.a','GBR.a'],WEO=['USA.x','JPN.x','KOR.x','DEU.x'])
        jobs = h.plan(keys)
        self.assertEqual(len(jobs),9)
        self.assertEqual(h.plan(keys),jobs)

    def test_missing_confidentiality(self):
        raw = b'<r><DataSet><Series FREQ="Q" BORROWERS_CTY="X" DSR_BORROWERS="P"><Obs TIME_PERIOD="2020-Q1" OBS_VALUE="NaN" OBS_STATUS="M" OBS_CONF="F"/></Series></DataSet></r>'
        def parse(body):
            return list(h.normalize('DSR',['Q.X.P'],body))
        self.assertEqual(parse(raw)[0][1:4],('2020Q1',None,'missing'))
        for src in (raw.replace(b'"M"',b'"A"'), raw.replace(b'"F"',b'"C"'),raw.replace(b'"X"',b'"Y"')):
            with self.assertRaises(ValueError):
                parse(src)

    def test_actual_boundary(self):
        raw = b'<r><DataSet SECURITY_CLASSIFICATION="PUB" ACCESS_SHARING_LEVEL="PUBLIC_OPEN"><Group COUNTRY="A" INDICATOR="X" LATEST_ACTUAL_ANNUAL_DATA="2020"/><Series COUNTRY="A" INDICATOR="X" FREQUENCY="A"><Obs TIME_PERIOD="2021" OBS_VALUE="0"/></Series></DataSet></r>'
        def kind(body):
            return list(h.normalize('WEO',['A.X.A'],body))[0][3]
        self.assertEqual(kind(raw),'estimate_or_forecast')
        self.assertEqual(kind(raw.replace(b'2020',b'2021')),'observed')
        self.assertEqual(kind(raw.replace(b'2020',b'')),'unknown')
