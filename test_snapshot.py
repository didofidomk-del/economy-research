import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import snapshot
import test_fx


class Snapshot(unittest.TestCase):
    def setUp(self):
        case = test_fx.Collection()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.collect()
        self.source = case.path
        self.store = {}
        self.patch = patch("snapshot.rclone", side_effect=self.transfer)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def transfer(self, op, src, *args):
        if op == "copyto":
            if src.startswith("remote/"):
                Path(args[0]).write_bytes(self.store[src])
            else:
                self.store[args[0]] = Path(src).read_bytes()
        elif op == "cat":
            return self.store[src]
        elif op == "lsf":
            return "\n".join({k[len(src)+1:].split("/")[0] for k in self.store if k.startswith(src+"/")})
        elif op != "mkdir":
            raise AssertionError(op)

    def test_invalid_credentials_stop_before_drive(self):
        for key in ("", "sample", "SAMPLE", "invalid/path", " key"):
            with self.subTest(key=key), patch.dict("os.environ", FX_MODE="production", ECOS_API_KEY=key):
                with self.assertRaises(ValueError):
                    snapshot.main()
        snapshot.rclone.assert_not_called()

    def test_production_uses_separate_storage(self):
        with patch.dict("os.environ", FX_MODE="production", ECOS_API_KEY="mockkey", INITIALIZE="true"), \
                patch("snapshot.restore") as restore, patch("snapshot.fx.update") as update, \
                patch("snapshot.desk.update"), patch("snapshot.publish") as publish:
            snapshot.main()
        self.assertEqual(restore.call_args.args[0], "economy:production")
        self.assertEqual(restore.call_args.args[2:], (False, True))
        self.assertEqual(update.call_args.args[1], "mockkey")
        self.assertEqual(publish.call_args.args[0], "economy:production")
        self.assertFalse(publish.call_args.args[2])

    def test_brief_and_manifest_validation(self):
        (self.source / "brief.txt").write_bytes(b"wrong")
        with self.assertRaises(ValueError):
            snapshot.verify(self.source, False)
        with self.assertRaises(ValueError):
            snapshot.download("remote", self.source, {"unexpected": "bad"}, False)
        snapshot.rclone.assert_not_called()

    def test_incomplete_upload(self):
        version = snapshot.publish("remote", self.source, False)
        def damaged(op, src, *args):
            result = self.transfer(op, src, *args)
            if op == "copyto" and src.endswith("summary.json") and not src.startswith("remote/"):
                self.store[args[0]] += b" "
            return result
        with patch("snapshot.rclone", damaged), self.assertRaises(ValueError):
            snapshot.publish("remote", self.source, False)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(snapshot.restore("remote", Path(tmp), False), version)
            self.assertEqual(snapshot.verify(Path(tmp), False), snapshot.verify(self.source, False))

    def test_wrong_mode_and_missing_baseline(self):
        with self.assertRaises(ValueError):
            snapshot.publish("remote", self.source, True)
        with self.assertRaises(ValueError):
            snapshot.restore("remote", self.source, False)
        self.assertFalse(self.store)
