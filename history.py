"""Opt-in historical backfill and read-only inventory for a verified snapshot."""
import argparse
from contextlib import closing
import csv
from datetime import datetime, UTC
import json
import math
from pathlib import Path
import sqlite3
from urllib.parse import quote

import desk
import korea
import markets
import prices
import fx
import sources

ANNUAL = "731Y004/0000001/0000100"


def parse_average(body, first, last):
    data = json.loads(body)["StatisticSearch"]
    rows = data["row"]
    values = {}
    if len(rows) != int(data["list_total_count"]):
        raise ValueError("Partial ECOS response")
    for r in rows:
        if (r["STAT_CODE"],r["ITEM_CODE1"],r["ITEM_CODE2"],r["ITEM_NAME2"],r["UNIT_NAME"]) != (
                "731Y004","0000001","0000100","평균자료","원"):
            raise ValueError("Wrong ECOS series or basis")
        year = r["TIME"]
        v = float(r["DATA_VALUE"])
        if year in values or not math.isfinite(v) or v<=0:
            raise ValueError("Invalid annual observation")
        values[year] = v
    if set(values) != {str(i) for i in range(first,last+1)}:
        raise ValueError("Missing or unexpected year")
    return [sources.record("ECOS",ANNUAL,"원/미국달러 매매기준율 연평균",y,values[y],
                           "원/미국달러",fx.ECOS) for y in sorted(values)]


def averages(key,last):
    if key=="sample":
        for first in range(1964,last+1,10):
            end=min(first+9,last)
            url=f"{fx.ECOS}/sample/json/kr/1/10/731Y004/A/{first}/{end}/0000001/0000100"
            yield from parse_average(sources.get(url),first,end)
    else:
        secret=quote(fx.production_key(key),safe="")
        url=f"{fx.ECOS}/{secret}/json/kr/1/200/731Y004/A/1964/{last}/0000001/0000100"
        yield from parse_average(fx.fetch(url),1964,last)


def wdi(code,last,read=sources.get):
    url=("https://api.worldbank.org/v2/country/"+";".join(sources.COUNTRIES)+
         f"/indicator/{code}?format=json&date=1960:{last}&per_page=1000")
    meta,raw=json.loads(read(url))
    expected={(c,str(y)) for c in sources.COUNTRIES for y in range(1960,last+1)}
    if int(meta["pages"])!=1 or len(raw)!=int(meta["total"]) or len(raw)!=len(expected):
        raise ValueError("Incomplete WDI history")
    label,unit=sources.WDI[code]
    for r in raw:
        country,year=r["countryiso3code"],r["date"]
        if (country,year) not in expected or r["indicator"]["id"]!=code:
            raise ValueError("Unexpected WDI observation")
        expected.remove((country,year))
        if r["value"] is not None:
            yield sources.record("WB",country+"."+code,sources.COUNTRIES[country]+" "+label,
                                 year,r["value"],unit,url)


def backfill(folder,key,year):
    # The regular collector already handles the five most recent complete years.
    with closing(sqlite3.connect(folder/"fx.sqlite3")) as db, db:
        db.execute("BEGIN")
        annual=list(averages(key,year-1))
        desk.save(db,"economic",annual,datetime.now(UTC).isoformat())
        for code in sources.WDI:
            rows=list(wdi(code,year-6))
            if {r[1].split(".",1)[0] for r in rows}!=set(sources.COUNTRIES):
                raise ValueError("Empty country series")
            # Do not create revisions just because the API query window changed.
            changed=[]
            for r in rows:
                old=db.execute("""SELECT value,unit FROM economic WHERE org=? AND code=?
                    AND period=? ORDER BY revision DESC LIMIT 1""",(r[0],r[1],r[3])).fetchone()
                if old!=r[4:6]:
                    changed.append(r)
            desk.save(db,"economic",changed,datetime.now(UTC).isoformat())
        if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
            raise ValueError("Invalid history")


def annual_rows(db,first,last):
    if first>last:
        raise ValueError("Invalid year range")
    rows=db.execute("""SELECT period,value,unit,revision,url FROM economic
        WHERE org='ECOS' AND code=? AND period BETWEEN ? AND ?
        AND revision=(SELECT max(b.revision) FROM economic b WHERE b.org=economic.org
            AND b.code=economic.code AND b.period=economic.period) ORDER BY period""",
                    (ANNUAL,str(first),str(last))).fetchall()
    if [r[0] for r in rows]!=list(map(str,range(first,last+1))):
        raise ValueError("Incomplete annual history")
    return rows


def inventory(db,coverage,summary,detail=None):
    seen=set()
    archive=db.execute("SELECT 1 FROM sqlite_master WHERE type='view' AND name='ecos_current'").fetchone()
    for org,key,label,period,value,unit,url,*_ in coverage["series"]:
        if (org,key) in seen:
            raise ValueError("Duplicate catalog key")
        seen.add((org,key))
        table=next((t for t in ("rates","indicators","macro","asia") if key in summary[t]),None)
        if archive and org=="ECOS":
            merged=korea.merged(db,key,table,unit)
            dates=list(merged)
            if detail is not None:
                detail[key]=(label,merged)
        elif table:
            field="day" if table in ("rates","indicators") else "start"
            dates=[r[0] for r in db.execute(f"SELECT DISTINCT {field} FROM {table} WHERE series=? ORDER BY 1",(key,))]
        else:
            dates=[r[0] for r in db.execute("SELECT DISTINCT period FROM economic WHERE org=? AND code=? ORDER BY 1",(org,key))]
        if not dates:
            raise ValueError("Missing catalog series")
        mode="연간" if len(period)==4 else "분기" if "Q" in period else "월간" if len(period)==7 else "일간"
        gaps=""
        if mode=="연간":
            gaps=" ".join(str(y) for y in range(int(dates[0]),int(dates[-1])+1) if str(y) not in dates)
        yield org,key,label,unit,mode,dates[0],dates[-1],len(dates),gaps,url


def export_prices(db,out):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='price_backfills'").fetchone():
        return
    current=[]
    revisions=[]
    for code in prices.FIRST:
        records=db.execute("""SELECT start,value,unit,revision,collected_at,source FROM asia
            WHERE series=? ORDER BY start,revision""",(code,))
        latest={}
        for day,value,unit,rev,stamp,url in records:
            period=day[:7]
            if day!=period+"-01" or unit!="YoY %" or rev!=(latest[period][4]+1 if period in latest else 1):
                raise ValueError("Invalid price version")
            row=(code,fx.asia.LABELS[code],period,value,rev,stamp,url)
            latest[period]=row
            revisions.append(row)
        prices.validated(code,[(p.replace("-",""),r[3],r[-1]) for p,r in latest.items()],
                         datetime.fromisoformat(max(latest)+"-01").date())
        current.extend(latest.values())
    for name,rows in [("series",current),("revisions",revisions)]:
        with (out/f"asia-prices-{name}.csv").open("w",encoding="utf-8-sig",newline="") as f:
            w=csv.writer(f)
            w.writerow(["코드","계열","관측월","전년 동월 대비(%)","버전","수집 UTC","출처"])
            w.writerows(rows)


def export(folder,out,first,last):
    import snapshot
    if snapshot.verify(folder,False)!=json.loads((folder/"verified.json").read_bytes()):
        raise ValueError("Unverified snapshot")
    with closing(sqlite3.connect((folder/"fx.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)) as db:
        detail={}
        coverage=json.loads((folder/"coverage.json").read_bytes())
        catalog=list(inventory(db,coverage,
                               json.loads((folder/"summary.json").read_bytes()),detail))
        annual=annual_rows(db,first,last)
        out.mkdir(parents=True,exist_ok=True)
        markets.export(db,out,coverage)
        export_prices(db,out)
        blanks=db.execute("""SELECT code,path,period,cycle,revision,collected,url
            FROM ecos_current WHERE raw IS NULL ORDER BY code,period""").fetchall() if detail else []
    if detail:
        with (out/"ECOS-missing.csv").open("w",encoding="utf-8-sig",newline="") as f:
            writer=csv.writer(f)
            writer.writerow(["코드","상세 코드","기간","주기","버전","수집 UTC","출처"])
            writer.writerows(blanks)
        with (out/"ECOS-series.csv").open("w",encoding="utf-8-sig",newline="") as f, (
                out/"ECOS-coverage.csv").open("w",encoding="utf-8-sig",newline="") as g:
            w,c=csv.writer(f),csv.writer(g)
            w.writerow(["코드","계열","기간","값","단위","원자료","원단위","상세 코드","버전","수집 UTC","출처","구분"])
            c.writerow(["코드","계열","상세 코드","주기","원단위","환산 제수","단위","시작","끝","관측 수","중간 결측"])
            for code,(label,rows) in detail.items():
                dates=list(rows)
                spec=korea.SPEC[code]
                gaps=korea.missing(dates,spec[1])
                c.writerow([code,label,*spec,rows[dates[-1]][1],dates[0],dates[-1],len(rows),
                            "거래·공표일 확인 필요" if gaps is None else " ".join(gaps)])
                w.writerows((code,label,p,*row) for p,row in rows.items())
    for name,head,rows in [
        ("catalog.csv",["기관","코드","계열","단위","주기","최초 관측","최종 관측","관측 수","연간 중간 결측연도","출처"],catalog),
        (f"ECOS-{first}-{last}.csv",["연도","원·달러 매매기준율 연평균","단위","버전","출처"],
         [(y,f"{v:.2f}",unit,revision,url) for y,v,unit,revision,url in annual])]:
        with (out/name).open("w",encoding="utf-8-sig",newline="") as f:
            writer=csv.writer(f)
            writer.writerow(head)
            writer.writerows(rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--first",type=int,default=1980)
    parser.add_argument("--last",type=int,default=2025)
    args=parser.parse_args()
    export(args.folder,args.output,args.first,args.last)
