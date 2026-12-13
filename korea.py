"""Full ECOS detail tables. Keep native precision and revisions separately."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, UTC
import json
import math
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import quote

import fx

SPEC = json.loads(Path(__file__).with_name("ecos.json").read_bytes())
START = {"A":"1900","Q":"1900Q1","M":"190001","D":"19000101"}


def period(raw, cycle):
    if cycle == "D" and re.fullmatch(r"[0-9]{8}", raw):
        return date.fromisoformat(raw).isoformat()
    if cycle == "M" and re.fullmatch(r"[0-9]{6}", raw):
        return date.fromisoformat(raw+"01").isoformat()[:7]
    if cycle in ("A","Q") and re.fullmatch("[0-9]{4}"+("Q[1-4]" if cycle=="Q" else ""), raw):
        return raw
    raise ValueError("period")


def retrieve(spec, end, secret, read=fx.fetch, size=1000):
    path, cycle, unit, divisor = spec
    table, items = path.split("/",1)
    start = START[cycle]
    stop = end.replace("-","")
    period(stop,cycle)
    first, total, values = 1, None, {}
    while total is None or first <= total:
        url = (f"{fx.ECOS}/{secret}/json/kr/{first}/{first+size-1}/"
               f"{table}/{cycle}/{start}/{stop}/{items}")
        for attempt in range(3):
            try:
                data = json.loads(read(url))["StatisticSearch"]
                break
            except Exception:
                if attempt == 2:
                    raise ValueError("response") from None
                time.sleep(2**attempt)
        count = int(data["list_total_count"])
        if count <= 0 or total not in (None,count) or len(data["row"]) != min(size,count-first+1):
            raise ValueError("page")
        total = count
        for r in data["row"]:
            actual = "/".join(filter(None,[r["STAT_CODE"]]+[r.get(f"ITEM_CODE{i}") for i in range(1,5)]))
            if actual != path or (r["UNIT_NAME"] or "").strip() != unit:
                raise ValueError("basis")
            t = period(r["TIME"],cycle)
            if not start <= r["TIME"] <= stop or t in values:
                raise ValueError("range")
            v = r["DATA_VALUE"]
            if v in (None,"","-",".."):
                values[t] = None
            else:
                if not math.isfinite(float(v)):
                    raise ValueError("number")
                values[t] = str(v)
        first += size
    if values.get(end) is None:
        raise ValueError("endpoint")
    return values


def store(db, code, values, unit, stamp):
    path,cycle,native,divisor = SPEC[code]
    old = {p:(r,v,u,s,d,w) for p,r,v,u,s,d,w in db.execute(
        """SELECT period,revision,raw,native,path,divisor,unit FROM ecos_archive
           WHERE code=? ORDER BY revision""",(code,))}
    changes = []
    for p,v in values.items():
        prev = old.get(p)
        if prev and prev[1:] == (v,native,path,divisor,unit):
            continue
        changes.append((code,p,prev[0]+1 if prev else 1,v,native,path,divisor,unit,cycle,stamp,fx.ECOS))
    db.executemany("INSERT INTO ecos_archive VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL)",changes)


SCHEMA = """CREATE TABLE IF NOT EXISTS ecos_archive(
    code TEXT,period TEXT,revision INTEGER,raw TEXT,native TEXT,path TEXT,
    divisor INTEGER,unit TEXT,cycle TEXT,collected TEXT,url TEXT,released TEXT,
    PRIMARY KEY(code,period,revision)) WITHOUT ROWID"""


def collect(folder,key):
    secret = quote(fx.production_key(key),safe="")
    data = json.loads((folder/"coverage.json").read_bytes())
    rows = {r[1]:r for r in data["series"] if r[0]=="ECOS"}
    if rows.keys()!=SPEC.keys():
        raise ValueError("Catalog drift")

    def load(code):
        try:
            return retrieve(SPEC[code],rows[code][3],secret)
        except Exception as exc:
            reason = str(exc)
            allowed = {"response","page","basis","period","range","number","endpoint"}
            print("ECOS",SPEC[code][0],reason if reason in allowed else "invalid",flush=True)
            return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = dict(zip(rows,pool.map(load,rows)))
    if None in results.values():
        raise ValueError("Incomplete ECOS archive")
    with closing(sqlite3.connect(folder/"fx.sqlite3")) as db, db:
        db.execute("BEGIN")
        db.execute(SCHEMA)
        stamp = datetime.now(UTC).isoformat()
        for code,values in results.items():
            store(db,code,values,rows[code][5].strip(),stamp)
        db.execute("""CREATE VIEW IF NOT EXISTS ecos_current AS
            SELECT *, CAST(raw AS REAL)/divisor AS value FROM ecos_archive a
            WHERE revision=(SELECT max(revision) FROM ecos_archive b
                WHERE b.code=a.code AND b.period=a.period)""")
        if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
            raise ValueError("Archive integrity")


def missing(dates, cycle):
    if cycle=="D":
        return None  # A calendar-day gap is not necessarily a missing observation.
    n = {"A":1,"Q":4,"M":12}[cycle]
    known = set(dates)
    for_year = {"A":"","Q":"Q{}","M":"-{:02d}"}[cycle]
    expected = (str(y)+for_year.format(i) for y in range(int(dates[0][:4]),int(dates[-1][:4])+1)
                for i in range(1,n+1))
    return [p for p in expected if dates[0]<p<dates[-1] and p not in known]


def merged(db,code,table,unit):
    """Prefer detailed observations on overlap. Append later routine releases."""
    rows = {}
    cycle = SPEC[code][1]
    for p,v,u,raw,native,path,rev,stamp,url in db.execute(
            """SELECT period,value,unit,raw,native,path,revision,collected,url
               FROM ecos_current WHERE code=? ORDER BY period""",(code,)):
        if u != unit.strip():
            raise ValueError("Changed unit")
        if v is not None:
            rows[p] = (v,u,raw,native,path,rev,stamp,url,"상세")
    if not rows:
        raise ValueError("Empty archive")
    last = max(rows)
    if table in ("macro","rates","indicators"):
        field = "start" if table=="macro" else "day"
        cursor = db.execute(f"""SELECT {field},value,unit,revision,collected_at,source
            FROM {table} WHERE series=? ORDER BY revision""",(code,))
    else:
        cursor = db.execute("""SELECT period,value,unit,revision,collected,url FROM economic
            WHERE org='ECOS' AND code=? ORDER BY revision""",(code,))
    for p,v,u,r,stamp,url in cursor:
        if table=="macro":
            p = p[:7] if cycle=="M" else p[:4]+"Q"+str((int(p[5:7])-1)//3+1)
        if p>last:
            if u.strip()!=unit.strip():
                raise ValueError("Routine unit mismatch")
            rows[p] = (v,u,v,u,"",r,stamp,url,"정기")
    return dict(sorted(rows.items()))
