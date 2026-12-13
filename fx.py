"""Daily KRW per USD observations. Run with --sample for a separate live smoke test."""
import argparse
import csv
import io
import json
import math
import os
import sqlite3
import tempfile
import urllib.request
from urllib.parse import quote
from contextlib import closing
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXKOUS"
ECOS = "https://ecos.bok.or.kr/api/StatisticSearch"
SOURCES = {"DEXKOUS": FRED, "731Y001/0000001": ECOS}
KST = timezone(timedelta(hours=9))


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.read().decode("utf-8-sig")
    except Exception:
        raise RuntimeError("Source request failed") from None


def fred(body):
    for row in csv.DictReader(io.StringIO(body)):
        yield date.fromisoformat(row.get("observation_date") or row["DATE"]), row["DEXKOUS"]


def ecos(body):
    data = json.loads(body)["StatisticSearch"]
    if len(data["row"]) != int(data["list_total_count"]):
        raise ValueError("Incomplete response")
    for row in data["row"]:
        if (row["STAT_CODE"], row["ITEM_CODE1"], row["UNIT_NAME"]) != ("731Y001", "0000001", "원"):
            raise ValueError("Unexpected series or unit")
        yield date.fromisoformat(row["TIME"]), row["DATA_VALUE"]


def validate(rows, today, start=date.min):
    values = {}
    for day, raw in rows:
        if not start <= day <= today or day in values:
            raise ValueError("Invalid observation date")
        if raw in (None, "", "."):
            continue
        value = float(raw)
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Invalid rate")
        values[day] = value
    if len(values) < 2:
        raise ValueError("Insufficient observations")
    return values


def production_key(key):
    if not key or key.lower() == "sample" or not key.isprintable() or key.strip() != key or "/" in key or key in (".", ".."):
        raise ValueError("Valid ECOS_API_KEY required")
    return key


def update(root, key, today, sample=False, get=fetch):
    if not sample:
        production_key(key)
    start = today - timedelta(days=9 if sample else 365)
    limit = 10 if sample else 366
    url = f"{ECOS}/{quote(key, safe='')}/json/kr/1/{limit}/731Y001/D/{start:%Y%m%d}/{today:%Y%m%d}/0000001"
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "fx.sqlite3", timeout=0)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS rates(
            series TEXT, day TEXT, revision INTEGER, value REAL NOT NULL CHECK(value>0),
            source TEXT, unit TEXT, released_at TEXT, collected_at TEXT,
            PRIMARY KEY(series, day, revision))""")
        result = {"as_of": str(today), "sample": sample, "rates": {}}
        for name, rows in [("DEXKOUS", fred(get(FRED))), ("731Y001/0000001", ecos(get(url)))]:
            values = validate(rows, today, start if name != "DEXKOUS" else date.min)
            stamp = datetime.now(UTC).isoformat()
            for day, value in values.items():
                prev = db.execute("""SELECT revision,value FROM rates WHERE series=? AND day=?
                    ORDER BY revision DESC LIMIT 1""", (name, str(day))).fetchone()
                if prev and prev[1] == value:
                    continue
                db.execute("INSERT INTO rates VALUES(?,?,?,?,?,?,NULL,?)",
                           (name, str(day), prev[0]+1 if prev else 1, value, SOURCES[name], "KRW/USD", stamp))
            latest, prior = db.execute("""SELECT day,value FROM rates WHERE series=?
                ORDER BY day DESC, revision DESC LIMIT 1""", (name,)).fetchone()
            if latest != str(max(values)):
                raise ValueError("Source regressed")
            previous, current = sorted(values)[-2:]
            result["rates"][name] = dict(day=latest, value=prior, previous_day=str(previous),
                change_pct=round((prior / values[previous] - 1) * 100, 6),
                stale=(today-current).days > 7, source=SOURCES[name], unit="KRW/USD")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Database integrity failed")
        with tempfile.NamedTemporaryFile(dir=root, delete=False, mode="w", encoding="utf8") as tmp:
            json.dump(result, tmp, indent=2, allow_nan=False)
        db.commit()
        os.replace(tmp.name, root / "summary.json")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", action="store_true")
    sample = parser.parse_args().sample
    key = "sample" if sample else os.getenv("ECOS_API_KEY")
    if not key:
        parser.error("ECOS_API_KEY required")
    try:
        update(Path("sample" if sample else "data"), key, datetime.now(KST).date(), sample)
    except Exception:
        raise SystemExit("Collection or validation failed") from None
