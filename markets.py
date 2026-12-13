"""Historical ECB reference rates, Treasury par yields and TAIEX closes."""
from collections import defaultdict
from contextlib import closing
import csv
from datetime import UTC, date, datetime
import io
import json
import re
import sqlite3
import time
import zipfile

import desk
import sources

ECB = sources.ECB.replace("-90d.xml",".zip")
TW = "https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date="
KEYS = ({("ECB",k) for k in sources.CURRENCY} |
        {("UST",k) for k in sources.TENORS} | {("TWSE","TAIEX")})
START = {("ECB",k):"1999-01-04" for k in sources.CURRENCY}
START.update({("UST",k):"1990-01-02" for k in sources.TENORS})
START.update({("ECB","CNY"):"2005-04-01",("ECB","IDR"):"2005-04-01",
              ("ECB","INR"):"2009-01-02",("ECB","MXN"):"2008-01-02",
              ("ECB","BRL"):"2008-01-02",("TWSE","TAIEX"):"1999-01-05",
              ("UST","20YEAR"):"1993-10-01",("UST","1MONTH"):"2001-07-31",
              ("UST","2MONTH"):"2018-10-16",("UST","4MONTH"):"2022-10-19"})


def euro(body):
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        entry=archive.getinfo("eurofxref-hist.csv")
        if entry.file_size>20_000_000:
            raise ValueError("Unexpected ECB file size")
        with archive.open(entry) as raw:
            for row in csv.DictReader(io.TextIOWrapper(raw,encoding="utf-8-sig")):
                for code in sources.CURRENCY:
                    if row[code]!="N/A":
                        yield sources.record("ECB",code,"유로 대비 "+code,row["Date"],
                                             row[code],code+"/EUR",ECB)


def taiwan(read,month):
    url=TW+month.strftime("%Y%m01")+"&response=json"
    data=json.loads(read(url))
    if (data["stat"]!="OK" or data["fields"]!=["日期","開盤指數","最高指數","最低指數","收盤指數"]
            or not data["data"]):
        raise ValueError("Invalid TWSE month")
    for raw,opening,high,low,close in data["data"]:
        if not re.fullmatch(r"[0-9]{2,3}/[0-9]{2}/[0-9]{2}",raw.strip()):
            raise ValueError("Invalid ROC date")
        y,m,d=map(int,raw.split("/"))
        day=date(y+1911,m,d)
        if day.replace(day=1)!=month:
            raise ValueError("Wrong TWSE month")
        value=float(close.replace(",",""))
        if not 0<float(low.replace(",",""))<=value<=float(high.replace(",","")):
            raise ValueError("Invalid TWSE close")
        yield sources.record("TWSE","TAIEX","대만 가권지수",str(day),value,"포인트",url)


def fetch(cutoffs,read=sources.get,pause=3.1):
    yield from euro(read(ECB))
    for year in range(1990,int(cutoffs["UST"][:4])+1):
        rows=list(sources.treasury(read,year))
        if not rows or any(int(r[3][:4])!=year for r in rows):
            raise ValueError("Wrong Treasury year")
        yield from rows
    for year in range(1999,int(cutoffs["TWSE"][:4])+1):
        for m in range(1,13):
            month=date(year,m,1)
            if str(month)>cutoffs["TWSE"]:
                return
            yield from taiwan(read,month)
            time.sleep(pause)


def allowed_gap(key,day):
    if key==("UST","30YEAR") and "2002-02-18"<=day<"2006-02-09":
        return "30년물 공시 중단"
    if key==("UST","3MONTH") and day in ("2008-12-10","2008-12-18","2008-12-24"):
        return "재무부 원자료 공란"
    raise ValueError("Unexpected missing observation")


def validate(rows,latest):
    if set(latest)!=KEYS:
        raise ValueError("Incomplete current catalog")
    data=defaultdict(dict)
    calendars=defaultdict(set)
    for row in rows:
        org,code,label,day,value,unit=row[:6]
        key=org,code
        if str(date.fromisoformat(day))!=day or day in data[key]:
            raise ValueError("Invalid or duplicate market date")
        if day>latest[key][3]:
            continue
        if unit!=latest[key][5] or (org!="UST" and value<=0):
            raise ValueError("Invalid unit or level")
        data[key][day]=row
        calendars[org].add(day)
    for key,r in latest.items():
        series=data[key]
        if not series or min(series)!=START[key] or max(series)!=r[3] or series[r[3]][4]!=r[4]:
            raise ValueError("Market endpoint mismatch: "+key[1])
        for d in calendars[key[0]]-series.keys():
            if START[key]<=d<=r[3]:
                allowed_gap(key,d)
    for org,days in calendars.items():
        ordered=sorted(map(date.fromisoformat,days))
        # Long closures require review before accepting an incomplete file.
        if any((b-a).days>16 for a,b in zip(ordered,ordered[1:])):
            raise ValueError("Review market calendar: "+org)
    return data


def reconcile(db,data,write=False):
    changes=[]
    for (org,code),series in data.items():
        old={p:(v,u) for p,v,u in db.execute("""SELECT period,value,unit FROM economic
            WHERE org=? AND code=? ORDER BY revision""",(org,code))}
        if old.keys()-series.keys():
            raise ValueError("Stored date missing from archive")
        for day,row in series.items():
            if old.get(day)!=row[4:6]:
                if not write or day in old:
                    raise ValueError("Market observation mismatch: "+code+" "+day)
                changes.append(row)
    if changes:
        desk.save(db,"economic",changes,datetime.now(UTC).isoformat())
    return len(changes)


def collect(folder,read=sources.get,pause=3.1):
    info=json.loads((folder/"coverage.json").read_bytes())
    latest={tuple(r[:2]):r for r in info["series"] if tuple(r[:2]) in KEYS}
    cutoffs={org:max(r[3] for r in latest.values() if r[0]==org) for org in ("ECB","UST","TWSE")}
    data=validate(fetch(cutoffs,read,pause),latest)
    with closing(sqlite3.connect(folder/"fx.sqlite3")) as db, db:
        db.execute("BEGIN")
        count=reconcile(db,data,True)
        reconcile(db,data)
        db.execute("""CREATE TABLE IF NOT EXISTS market_backfills(
                      collected TEXT PRIMARY KEY,added INTEGER NOT NULL)""")
        db.execute("INSERT INTO market_backfills VALUES(?,?)",(datetime.now(UTC).isoformat(),count))
        if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
            raise ValueError("Database integrity")
    return count


def export(db,out,coverage):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='market_backfills'").fetchone():
        return
    latest={tuple(r[:2]):r for r in coverage["series"] if tuple(r[:2]) in KEYS}
    if latest.keys()!=KEYS:
        return
    records=db.execute("""SELECT org,code,indicator,period,value,unit,url,yoy,released,
                          collected,revision FROM economic a
        WHERE org IN ('ECB','UST','TWSE') AND revision=(
          SELECT max(b.revision) FROM economic b
          WHERE b.org=a.org AND b.code=a.code AND b.period=a.period)
        ORDER BY org,code,period""")
    data=validate(records,latest)
    calendars=defaultdict(set)
    for (org,code),series in data.items():
        calendars[org].update(series)
    with (out/"markets-series.csv").open("w",encoding="utf-8-sig",newline="") as f, (
            out/"markets-missing.csv").open("w",encoding="utf-8-sig",newline="") as g:
        w,c=csv.writer(f),csv.writer(g)
        w.writerow(["기관","코드","지표","날짜","값","단위","출처","수집 UTC","버전"])
        c.writerow(["기관","코드","날짜","사유","출처"])
        for key,series in data.items():
            org,code=key
            w.writerows((*row[:7],*row[9:]) for row in series.values())
            start,end=min(series),max(series)
            for d in sorted(calendars[org]-series.keys()):
                if start<=d<=end:
                    c.writerow([org,code,d,allowed_gap(key,d),sources.UST+d[:4]])
