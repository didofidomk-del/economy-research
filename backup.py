"""Read only committed production versions. Never mirror deletions."""
import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import time
import zipfile
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

import snapshot

ROOT = Path(__file__).resolve().parent
REMOTE = "economy:production"


def backup_code(dest):
    dest.mkdir(parents=True, exist_ok=True)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    archive = dest / (commit + ".zip")
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        stage = Path(tmp) / "code.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", str(stage), commit], cwd=ROOT, check=True)
        with zipfile.ZipFile(stage) as z:
            if z.testzip() or z.comment.decode() != commit:
                raise ValueError("Invalid code archive")
        if not archive.exists() or archive.read_bytes() != stage.read_bytes():
            os.replace(stage, archive)


def sync(dest,refresh=False):
    dest.mkdir(parents=True, exist_ok=True)
    paths = snapshot.rclone("lsf", REMOTE, "-R", "--files-only", "--include", "verified.json")
    versions = sorted({v for line in paths.splitlines() for v, _, file in [line.partition("/")]
                       if snapshot.VERSION.fullmatch(v) and file == "verified.json"})
    if not versions:
        raise ValueError("No published snapshots")
    count = 0
    for version in versions:
        folder = dest / version
        marker = folder / "verified.json"
        if marker.is_file():
            try:
                if snapshot.verify(folder, False) == json.loads(marker.read_bytes()):
                    continue
            except (ValueError, KeyError, OSError, sqlite3.Error):
                pass
        remote = REMOTE + "/" + version
        digest = json.loads(snapshot.rclone("cat", remote + "/verified.json"))
        with tempfile.TemporaryDirectory(dir=dest) as tmp:
            stage = Path(tmp) / "verified"
            stage.mkdir()
            snapshot.download(remote, stage, digest, False)
            (stage / "verified.json").write_text(json.dumps(digest), encoding="utf8")
            if folder.exists():
                previous = dest / (version + ".prior-" + uuid.uuid4().hex)
                folder.rename(previous)
                try:
                    stage.rename(folder)
                except OSError:
                    previous.rename(folder)
                    raise
            else:
                stage.rename(folder)
        count += 1
    if refresh:
        import explore
        explore.refresh(dest/versions[-1],dest.parent/"Reports")
    return count


def lightweight(root):
    import explore
    remote="economy:editorial/"
    def status():
        return json.loads(snapshot.rclone("cat",remote+"economy-status.txt"))
    gate=status()
    if gate["status"]!="ready":
        raise RuntimeError("Publication pending")
    packet=snapshot.rclone("cat",remote+"economy-latest.txt").encode()
    if hashlib.sha256(packet).hexdigest()!=gate["sha256"]:
        raise ValueError("Writing packet mismatch")
    data=json.loads(packet)
    if (data["version"],data["date"])!=(gate["version"],gate["date"]):
        raise ValueError("Mixed versions")
    dest=root/"Reports"
    dest.mkdir(parents=True,exist_ok=True)
    target=dest/explore.LATEST
    expected=data["explorer_sha256"]
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest()==expected:
        return 0
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        stage=Path(tmp)/target.name
        snapshot.rclone("copyto",remote+target.name,str(stage),"--ignore-times")
        if hashlib.sha256(stage.read_bytes()).hexdigest()!=expected or gate!=status():
            raise ValueError("Explorer changed or damaged")
        os.replace(stage,target)
    return 1


def run(root):
    root.mkdir(parents=True, exist_ok=True)
    os.environ["RCLONE_CONFIG"] = str(ROOT / ".private" / "economy.conf")
    log = root / "backup.log"
    with log.open("a", encoding="utf8") as out:
        print(datetime.now(UTC).isoformat(), file=out, end=" ")
        try:
            backup_code(root / "Code")
            for attempt in range(3):
                try:
                    copied=lightweight(root)
                    break
                except (RuntimeError,subprocess.TimeoutExpired):
                    if attempt==2:
                        raise
                    print("retry",attempt+1,end=" ",file=out,flush=True)
                    time.sleep(5*(attempt+1))
            print("verified, explorer copied",copied,file=out)
            try:
                import combined
                combined.refresh(root / "Reports")
            except Exception as error:
                print("Combined explorer incomplete",type(error).__name__,file=out)
            try:
                import storage_report
                storage_report.report(root,REMOTE)
            except Exception as error:
                print("Storage report incomplete",type(error).__name__,file=out)
        except Exception as exc:
            print("failed", type(exc).__name__, file=out)
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    run(parser.parse_args().destination.resolve())
