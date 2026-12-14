import json
import unittest
import provider_catalog as c


class Catalog(unittest.TestCase):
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
