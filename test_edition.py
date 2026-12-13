import unittest
import edition


class Proof(unittest.TestCase):
    def test_check(self):
        page=["title","lead","fx",[["heading","text"]],"note","source","https://example.org"]
        issue={"version":"v","editions":{"Daily":[page]}}
        edition.check(issue,"v")
        with self.assertRaises(ValueError):
            edition.check(issue,"old")
        page[-1]="file:///invalid"
        with self.assertRaises(ValueError):
            edition.check(issue,"v")

    def test_path(self):
        with self.assertRaises(ValueError):
            edition.check({"version":"v","editions":{"../invalid":[]}},"v")
