"""Private mirror of public ministry pages for runners outside Korea."""
import gzip
import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import fx
import sources
import trade

REMOTE = "economy:inputs/trade.json.gz"


def validate(pages,today):
    rows = list(sources.ministry(lambda url:pages[url].encode("utf8")))
    last = max(r[3] for r in rows)
    if last != str(today.replace(day=1)-timedelta(days=1))[:7] and not (
            today.day <= 3 and last == str((today.replace(day=1)-timedelta(days=1)).replace(day=1)-timedelta(days=1))[:7]):
        raise ValueError("Outdated ministry release")
    return rows


def stage(rclone):
    pages = {}
    def fetch(url):
        raw = sources.get(url)
        pages[url] = raw.decode("utf-8-sig")
        return raw
    list(sources.ministry(fetch))
    validate(pages,datetime.now(fx.KST).date())
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp)/"trade.json.gz"
        file.write_bytes(gzip.compress(json.dumps(pages,ensure_ascii=False).encode("utf8"),mtime=0))
        rclone("copyto",str(file),REMOTE,"--checksum")
        if load(rclone,datetime.now(fx.KST).date()) != validate(pages,datetime.now(fx.KST).date()):
            raise ValueError("Mirror mismatch")


def load(rclone,today):
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp)/"trade.json.gz"
        rclone("copyto",REMOTE,str(file))
        with gzip.open(file) as stream:
            return validate(json.loads(stream.read(8000000)),today)


def refresh(root,rclone):
    marker = root/"trade-checked.txt"
    day = str(datetime.now(fx.KST).date())
    if marker.exists() and marker.read_text()==day:
        return
    stage(rclone)
    marker.write_text(day)
