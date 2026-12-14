import json
import unittest
import provider_catalog as c


class Catalog(unittest.TestCase):
    def test_dimensions(self):
        xml=b'<r><DataStructure id="A" agencyID="B" version="1"><DimensionList><Dimension id="time" position="1"/><Dimension id="place" position="0"/></DimensionList></DataStructure></r>'
        ref=dict(id="A",agencyID="B",version="1")
        self.assertEqual(c.dimensions(xml,ref),["place","time"])
        with self.assertRaises(ValueError):
            c.dimensions(xml.replace(b'position="0"',b'position="1"'),ref)
        with self.assertRaises(ValueError):
            c.dimensions(xml,ref|dict(version="2"))

    def test_update_year(self):
        with c.tempfile.TemporaryDirectory() as tmp:
            target=c.Path(tmp)/"example.zip"
            with c.zipfile.ZipFile(target,"w") as z:
                z.writestr("dataflows.csv","header\nOECD,ESTAT,series,1,test,url\n")
                z.writestr("BOJ-series.csv","header\nFM01,A,a,u,DAILY,1,2,20240101,url\n"
                           "FM01,B,b,u,DAILY,1,2,20250101,url\n")
            counts=c.profile(target,target.with_suffix(".csv"),2025)
            self.assertEqual(sum(counts.values()),3)
            self.assertEqual(counts["BOJ","FM01","DAILY","2025년 갱신"],1)
            self.assertEqual(counts["BOJ","FM01","DAILY","과거 갱신"],1)

    def test_preserve_agency(self):
        payload=b'<Dataflows><Dataflow agencyID="OTHER" id="A" version="2"><Name>Test</Name></Dataflow></Dataflows>'
        self.assertEqual(list(c.flows("OECD",payload))[0][:4],("OECD","OTHER","A","2"))
        self.assertEqual(c.safe(["=A1"]),["'=A1"])

    def test_duplicate_paths(self):
        r=dict(SERIES_CODE="A",NAME_OF_TIME_SERIES="test",UNIT="u",FREQUENCY="MONTHLY",
               START_OF_THE_TIME_SERIES="199901",END_OF_THE_TIME_SERIES="200001",LAST_UPDATE="200002")
        def parse(second):
            obj=dict(STATUS=200,DB="TEST",RESULTSET=[dict(SERIES_CODE=""),r,second])
            return list(c.boj("TEST",json.dumps(obj)))
        self.assertEqual(len(parse(r)),1)
        with self.assertRaises(ValueError):
            parse(r|dict(UNIT="v"))
