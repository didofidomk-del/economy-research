import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import backup
import snapshot
import test_fx


class Backup(unittest.TestCase):
    def test_retry_transfer_only(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(backup.os.environ), \
                patch("backup.backup_code"),patch("backup.time.sleep"),patch("storage_report.report"), \
                patch("combined.refresh") as combined, \
                patch("backup.lightweight",side_effect=[RuntimeError(),1]) as sync:
            backup.run(Path(tmp))
            combined.assert_called_once_with(Path(tmp)/"Reports")
            self.assertEqual(sync.call_count,2)
            with patch("backup.lightweight",side_effect=ValueError()) as invalid:
                with self.assertRaises(ValueError):
                    backup.run(Path(tmp))
                self.assertEqual(invalid.call_count,1)

    def test_copy_repair_and_remote_deletion(self):
        case = test_fx.Collection()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.collect()
        key = "1"*20 + "-" + "a"*32
        other = key.replace("a", "b")
        digest = snapshot.verify(case.path, False)
        def transfer(op, *args):
            return key + "/verified.json" if op == "lsf" else json.dumps(digest)
        def copy(remote, stage, hashes, sample):
            for file in snapshot.FILES:
                shutil.copyfile(case.path / file, stage / file)
        with tempfile.TemporaryDirectory() as tmp, patch("snapshot.rclone", transfer), patch("snapshot.download", copy):
            dest = Path(tmp)
            (dest / other).mkdir()
            self.assertEqual(backup.sync(dest), 1)
            self.assertEqual(backup.sync(dest), 0)
            self.assertTrue((dest / other).is_dir())
            local = dest / key / "summary.json"
            local.write_bytes(b"damaged")
            with patch("snapshot.download", side_effect=TimeoutError), self.assertRaises(TimeoutError):
                backup.sync(dest)
            self.assertEqual(local.read_bytes(), b"damaged")
            self.assertEqual(backup.sync(dest), 1)
            self.assertEqual(snapshot.verify(dest / key, False), digest)
