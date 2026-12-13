"""Single-writer, append-only snapshots for the dedicated economy remote."""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import fx
import desk

FILES = ("fx.sqlite3", "summary.json", "brief.txt", "charts.html")
VERSION = re.compile(r"[0-9]{20}-[a-f0-9]{32}")


def rclone(*args):
    result = subprocess.run(["rclone", *args], capture_output=True, timeout=90)
    if result.returncode:
        raise RuntimeError("Storage operation failed")
    return result.stdout.decode("utf8")


def verify(folder, sample):
    info = json.loads((folder / FILES[1]).read_bytes())
    if info["sample"] is not sample or info["rates"].keys() != fx.SOURCES.keys():
        raise ValueError("Unexpected dataset")
    uri = (folder / FILES[0]).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Invalid database")
        for name, item in info["rates"].items():
            row = db.execute("""SELECT day,value,source,unit FROM rates WHERE series=?
                              ORDER BY day DESC,revision DESC LIMIT 1""", (name,)).fetchone()
            if row != (item["day"], item["value"], fx.SOURCES[name], "KRW/USD"):
                raise ValueError("Summary mismatch")
        if "indicators" in info or db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='indicators'").fetchone():
            if info.get("indicators", {}).keys() != fx.INDICATORS.keys():
                raise ValueError("Incomplete indicators")
            for name, item in info["indicators"].items():
                source, unit, _ = fx.INDICATORS[name]
                row = db.execute("""SELECT day,value,source,unit FROM indicators WHERE series=?
                                  ORDER BY day DESC,revision DESC LIMIT 1""", (name,)).fetchone()
                if row != (item["day"], item["value"], source, unit) or (item["unit"], item["source"]) != (unit, source):
                    raise ValueError("Indicator mismatch")
        if "macro" in info or db.execute("SELECT 1 FROM sqlite_master WHERE name='macro'").fetchone():
            if info.get("macro") != fx.macro.briefing(db, datetime.fromisoformat(info["as_of"]).date()):
                raise ValueError("Macro summary mismatch")
        if "asia" in info or db.execute("SELECT 1 FROM sqlite_master WHERE name='asia'").fetchone():
            if info.get("asia") != fx.asia.summary(db, datetime.fromisoformat(info["as_of"]).date()):
                raise ValueError("Asia summary mismatch")
        if "charts_version" in info:
            version = 2 if "asia" in info else 1
            if info["charts_version"] != version or (folder / "charts.html").read_bytes() != fx.charts.render(db, info).encode("utf8"):
                raise ValueError("Chart mismatch")
        extra = dict(db.execute("SELECT * FROM artifacts")) if db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='artifacts'").fetchone() else None
    names = FILES if "charts_version" in info else FILES[:3] if "macro" in info else FILES[:2]
    if extra is not None:
        if extra != {n: hashlib.sha256((folder/n).read_bytes()).hexdigest() for n in desk.FILES}:
            raise ValueError("Report mismatch")
        names += desk.FILES
    if "macro" in info and (folder / "brief.txt").read_bytes() != fx.brief.render(info).encode("utf8"):
        raise ValueError("Brief mismatch")
    return {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in names}


def download(remote, folder, expected, sample):
    if not isinstance(expected, dict) or set(expected) not in (set(FILES+desk.FILES), set(FILES), set(FILES[:3]), set(FILES[:2])):
        raise ValueError("Unexpected manifest")
    for name in expected:
        rclone("copyto", remote + "/" + name, str(folder / name), "--ignore-times")
    if verify(folder, sample) != expected:
        raise ValueError("Digest mismatch")


def publish(remote, folder, sample):
    digest = verify(folder, sample)
    version = datetime.now(UTC).strftime("%Y%m%d%H%M%S%f") + "-" + uuid.uuid4().hex
    target = remote + "/" + version
    for name in digest:
        rclone("copyto", str(folder / name), target + "/" + name, "--immutable")
    with tempfile.TemporaryDirectory() as tmp:
        download(target, Path(tmp), digest, sample)
        marker = Path(tmp) / "verified.json"
        marker.write_text(json.dumps(digest), encoding="utf8")
        rclone("copyto", str(marker), target + "/verified.json", "--immutable")
        if json.loads(rclone("cat", target + "/verified.json")) != digest:
            raise ValueError("Marker mismatch")
    return version


def restore(remote, folder, sample, initialize=False):
    rclone("mkdir", remote)
    entries = rclone("lsf", remote, "--dirs-only").splitlines()
    versions = sorted((v.rstrip("/") for v in entries), reverse=True)
    for version in versions:
        if not VERSION.fullmatch(version):
            continue
        target = remote + "/" + version
        names=rclone("lsf",target).splitlines()
        if not sample and "compact.json" in names:
            import vault
            vault.restore(remote,version,folder)
            return version
        if "verified.json" not in names:
            continue
        digest = json.loads(rclone("cat", target + "/verified.json"))
        download(target, folder, digest, sample)
        (folder/"verified.json").write_text(json.dumps(digest),encoding="utf8")
        return version
    if entries or not initialize:
        raise ValueError("No verified baseline")


def main():
    mode = os.environ["FX_MODE"]
    if mode not in ("production", "sample"):
        raise ValueError("Unknown collection mode")
    sample = mode == "sample"
    remote = "economy:" + ("sample" if sample else "production")
    key = "sample" if sample else fx.production_key(os.getenv("ECOS_API_KEY"))
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        restore(remote, folder, sample, os.getenv("INITIALIZE") == "true")
        fx.update(folder, key, datetime.now(fx.KST).date(), sample)
        desk.update(folder, key)
        if not sample and os.getenv("BACKFILL_MARKETS")=="true":
            import markets
            markets.collect(folder)
        if not sample and os.getenv("BACKFILL_KOREA")=="true":
            import korea
            korea.collect(folder,key)
        if not sample and os.getenv("BACKFILL_HISTORY")=="true":
            import history
            info=json.loads((folder/"summary.json").read_bytes())
            history.backfill(folder,key,datetime.fromisoformat(info["as_of"]).year)
        if not sample and os.getenv("COMPACT_STORAGE")=="true":
            import vault
            vault.publish(remote,folder)
        else:
            publish(remote, folder, sample)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Snapshot verification failed. Check remote and credentials.") from None
