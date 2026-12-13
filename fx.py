"""Daily FX, policy rate, Treasury yields and broad dollar index. Run with --sample for a separate live smoke test."""
import argparse
import macro
import brief
import charts
import asia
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
POLICY = "722Y001/0101000"
INDICATORS = {
    POLICY: (ECOS, "%", "한국은행 기준금리"),
    "DGS2": (FRED.replace("DEXKOUS", "DGS2"), "%", "미국 국채 2년"),
    "DGS10": (FRED.replace("DEXKOUS", "DGS10"), "%", "미국 국채 10년"),
    "DTWEXBGS": (FRED.replace("DEXKOUS", "DTWEXBGS"), "Jan 2006=100", "명목 광의 달러지수"),
}
KST = timezone(timedelta(hours=9))


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.read().decode("utf-8-sig")
    except Exception:
        raise RuntimeError("Source request failed") from None


def fred(body, code="DEXKOUS"):
    for row in csv.DictReader(io.StringIO(body)):
        yield date.fromisoformat(row.get("observation_date") or row["DATE"]), row[code]


def ecos(body, expected=("731Y001", "0000001", "원")):
    data = json.loads(body)["StatisticSearch"]
    if len(data["row"]) != int(data["list_total_count"]):
        raise ValueError("Incomplete response")
    for row in data["row"]:
        if (row["STAT_CODE"], row["ITEM_CODE1"], row["UNIT_NAME"]) != expected:
            raise ValueError("Unexpected series or unit")
        yield date.fromisoformat(row["TIME"]), row["DATA_VALUE"]


def validate(rows, today, start=date.min, *, signed=False):
    values = {}
    for day, raw in rows:
        if not start <= day <= today or day in values:
            raise ValueError("Invalid observation date")
        if raw in (None, "", "."):
            continue
        value = float(raw)
        if not math.isfinite(value) or (not signed and value <= 0):
            raise ValueError("Invalid rate")
        values[day] = value
    if len(values) < 2:
        raise ValueError("Insufficient observations")
    return values


def production_key(key):
    if not key or key.lower() == "sample" or not key.isprintable() or key.strip() != key or "/" in key or key in (".", ".."):
        raise ValueError("Valid ECOS_API_KEY required")
    return key


def indicators(db, today, start, url, get):
    db.execute("""CREATE TABLE IF NOT EXISTS indicators(
        series TEXT, day TEXT, revision INTEGER, value REAL NOT NULL,
        source TEXT, unit TEXT, released_at TEXT, collected_at TEXT,
        PRIMARY KEY(series, day, revision))""")
    result = {}
    for name, (source, unit, label) in INDICATORS.items():
        if name == POLICY:
            endpoint = url.replace("/731Y001/D/", "/722Y001/D/").removesuffix("0000001") + "0101000"
            rows = ecos(get(endpoint), ("722Y001", "0101000", "연%"))
        else:
            rows = fred(get(source), name)
        values = validate(rows, today, start if name == POLICY else date.min, signed=unit == "%")
        current = dict()
        for day, revision, value in db.execute(
                "SELECT day,revision,value FROM indicators WHERE series=? ORDER BY day,revision", (name,)):
            current[day] = (revision, value)
        previous, latest = sorted(values)[-2:]
        if current and max(current) > str(latest):
            raise ValueError("Indicator regressed")
        stamp = datetime.now(UTC).isoformat()
        changes = []
        for day, value in values.items():
            version, old = current.get(str(day), (0, None))
            if old != value:
                changes.append((name, str(day), version+1, value, source, unit, stamp))
        db.executemany("INSERT INTO indicators VALUES(?,?,?,?,?,?,NULL,?)", changes)
        item = dict(label=label, source=source, unit=unit, day=str(latest), value=values[latest],
                    previous_day=str(previous), stale=(today-latest).days > 7)
        if unit == "%":
            item["change_bp"] = round((values[latest]-values[previous])*100, 6)
        else:
            item["change_pct"] = round((values[latest]/values[previous]-1)*100, 6)
        result[name] = item
    return result


def update(root, key, today, sample=False, get=fetch, release_get=asia.fetch):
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
        result = {"as_of": str(today), "sample": sample, "rates": {}, "charts_version": 1}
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
        result["indicators"] = indicators(db, today, start, url, get)
        result["macro"] = macro.collect(db, today, key, sample, get)
        result["asia"] = asia.collect(db, today, release_get,
                                      not sample and os.getenv("BACKFILL_PRICES")=="true")
        result["charts_version"] = 2
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Database integrity failed")
        with tempfile.NamedTemporaryFile(dir=root, delete=False, mode="w", encoding="utf8") as tmp:
            json.dump(result, tmp, indent=2, allow_nan=False)
        with tempfile.NamedTemporaryFile(dir=root, delete=False, mode="w", encoding="utf8", newline="\n") as draft:
            draft.write(brief.render(result))
        with tempfile.NamedTemporaryFile(dir=root, delete=False, mode="wb") as book:
            book.write(charts.render(db, result).encode("utf8"))
        db.commit()
        os.replace(book.name, root / "charts.html")
        os.replace(draft.name, root / "brief.txt")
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
