import unittest
import importlib.util
import sdmx_history as h


class History(unittest.TestCase):
    def test_imf_permission_per_series(self):
        raw = (b'<r><DataSet SECURITY_CLASSIFICATION="PUB" ACCESS_SHARING_LEVEL="PUBLIC_OPEN">'
               b'<Series COUNTRY="X" INDICATOR="PPI" TYPE_OF_TRANSFORMATION="IX" FREQUENCY="A">'
               b'<Obs TIME_PERIOD="2001" OBS_VALUE="1"/></Series>'
               b'<Series COUNTRY="Y" INDICATOR="PPI" TYPE_OF_TRANSFORMATION="IX" FREQUENCY="A" '
               b'SECURITY_CLASSIFICATION="OTHER" ACCESS_SHARING_LEVEL="PRIVATE">'
               b'<Obs TIME_PERIOD="2001" OBS_VALUE="never-parse"/></Series></DataSet></r>')
        keys=['X.PPI.IX.A','Y.PPI.IX.A']
        denied=set()
        rows=list(h.normalize('PPI',keys,raw,set(),denied))
        self.assertEqual(denied,{keys[1]})
        self.assertEqual([r[0] for r in rows],[keys[0]])
        with self.assertRaises(ValueError):
            list(h.normalize('PPI',keys,raw.replace(b'ACCESS_SHARING_LEVEL="PUBLIC_OPEN"',b''),set(),set()))

    def test_extra_partition(self):
        keys = {'POLICY':['D.US','M.US'],'GAP':['Q.US.P.A.A'],'FINMARK':['x'],'MONAGG':['y']}
        for k in ('ER','PPI'):
            keys[k] = [area+'.X.Y.M' for area in ('KOR','JPN','USA','DEU','FRA','BEL','CAN','AUS')]
        jobs=h.extra_plan(keys)
        for k, codes in keys.items():
            self.assertEqual(sorted(c for table,_,part in jobs if table==k for c in part),sorted(codes))
        self.assertEqual([j[1] for j in jobs if j[0]=='POLICY'],['M.','D.US'])
        for batch in h.batches(jobs,{0,1,2,3}):
            table,selector=h.selection(jobs,batch)
            if table in ('PPI','ER'):
                self.assertTrue(selector.endswith('...'))
                self.assertNotIn('KOR',selector)

    def test_rates_preserve_direction(self):
        raw=b'<r><DataSet SECURITY_CLASSIFICATION="PUB" ACCESS_SHARING_LEVEL="PUBLIC_OPEN"><Series COUNTRY="AAA" INDICATOR="USD_XDC" TYPE_OF_TRANSFORMATION="PA_RT" FREQUENCY="M" SCALE="0" REFERENCE_PERIOD="X"><Obs TIME_PERIOD="2000-M09" OBS_VALUE="0"/></Series></DataSet></r>'
        key='AAA.USD_XDC.PA_RT.M'
        row,=h.normalize('ER',[key],raw)
        self.assertEqual((row[0],row[1],row[2],row[7]),(key,'2000-09','0','X'))
        with self.assertRaises(ValueError):
            list(h.normalize('ER',['AAA.XDC_USD.PA_RT.M'],raw))

    def test_explicit_empty_is_not_an_omitted_series(self):
        raw = b'<r><DataSet SECURITY_CLASSIFICATION="PUB" ACCESS_SHARING_LEVEL="PUBLIC_OPEN"><Series COUNTRY="A" INDICATOR="X" FREQUENCY="A"/></DataSet></r>'
        empty = set()
        self.assertEqual(list(h.normalize('WEO',['A.X.A'],raw,empty)),[])
        self.assertEqual(empty,{'A.X.A'})
        with self.assertRaises(ValueError):
            list(h.normalize('WEO',['A.X.A','B.X.A'],raw,set()))

    @unittest.skipUnless(importlib.util.find_spec('duckdb'), 'DuckDB required')
    def test_combined_country_archive(self):
        jobs = [('WEO',c+'..A',[c+'.X.A']) for c in ['AAA','BBB']]
        raw = (b'<r><DataSet SECURITY_CLASSIFICATION="PUB" ACCESS_SHARING_LEVEL="PUBLIC_OPEN">'
               b'<Series COUNTRY="BBB" INDICATOR="X" FREQUENCY="A"><Obs TIME_PERIOD="2001" OBS_VALUE="2"/></Series>'
               b'<Series COUNTRY="AAA" INDICATOR="X" FREQUENCY="A"><Obs TIME_PERIOD="2000" OBS_VALUE="1"/></Series>'
               b'</DataSet></r>')
        with h.tempfile.TemporaryDirectory() as tmp, h.columns.connect() as db:
            parts = h.split_response(db,h.Path(tmp),jobs,[0,1],raw,'2002-01-01T00:00:00Z')
            for pos, data in parts.items():
                with h.zipfile.ZipFile(h.io.BytesIO(data)) as z:
                    meta = h.json.loads(z.read('meta.json'))
                    self.assertEqual(meta['codes'],jobs[pos][2])
                    self.assertIn('AAA+BBB..A',meta['request_url'])
                    path = h.Path(tmp)/f'{pos}.parquet'
                    path.write_bytes(z.read('rows.parquet'))
                    self.assertEqual(db.execute('SELECT series, numeric_value FROM read_parquet(?)',
                                     [str(path)]).fetchall(),[(jobs[pos][2][0],pos+1)])
            with self.assertRaises(ValueError):
                h.split_response(db,h.Path(tmp),jobs,[0,1],raw.replace(b'BBB',b'AAA'),'test')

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
