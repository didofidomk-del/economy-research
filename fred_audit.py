"""Compare a verified production snapshot with full FRED CSV series."""
import argparse
from contextlib import closing
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3

import fx
import macro
import snapshot


def compare(db, code, body, as_of):
    if code=="DEXKOUS":
        table,field,unit="rates","day","KRW/USD"
    elif code in fx.INDICATORS and "/" not in code:
        table,field,unit="indicators","day",fx.INDICATORS[code][1]
    else:
        table,field,unit="macro","start",macro.SERIES[code].unit
    source=macro.source(code)
    raw=list(fx.fred(body,code))
    dates=[d for d,_ in raw]
    if dates!=sorted(set(dates)) or any(v is None for _,v in raw):
        raise ValueError("Malformed FRED response")
    values=fx.validate(raw,as_of,signed=unit=="%")
    stored={}
    for day,value,revision,url,u,stamp in db.execute(
            f"""SELECT {field},value,revision,source,unit,collected_at FROM {table}
                WHERE series=? ORDER BY {field},revision""",(code,)):
        if (url,u)!=(source,unit):
            raise ValueError("Unexpected source or unit")
        d=date.fromisoformat(day)
        if revision!=stored.get(d,(None,0))[1]+1:
            raise ValueError("Broken revision sequence")
        stored[d]=(value,revision,stamp)
    if values!={d:r[0] for d,r in stored.items()}:
        raise ValueError(f"{code} differs from current FRED release")
    expected=set()
    day=dates[0]
    if table=="macro":
        step=macro.SERIES[code].step
        if day.day!=1 or (day.month-1)%step:
            raise ValueError("Invalid period start")
        while day<=dates[-1]:
            expected.add(day)
            day=macro.shift(day,step)
    else:
        while day<=dates[-1]:
            if day.weekday()<5:
                expected.add(day)
            day+=timedelta(days=1)
    if set(dates)-expected:
        raise ValueError("Unexpected frequency")
    blanks=set(dates)-values.keys()
    omitted=expected-set(dates)
    summary=(code,unit,min(values),max(values),len(values),len(blanks),len(omitted),
             sum(r-1 for _,r,_ in stored.values()),source)
    gaps=[(code,d,"원자료 공란" if d in blanks else "날짜 행 없음",source)
          for d in sorted(blanks|omitted)]
    rows=[(code,d,v,unit,r,t,source) for d,(v,r,t) in stored.items()]
    return summary,gaps,rows


def export(folder,out,read=fx.fetch):
    if snapshot.verify(folder,False)!=json.loads((folder/"verified.json").read_bytes()):
        raise ValueError("Unverified snapshot")
    data=json.loads((folder/"coverage.json").read_bytes())
    codes=[r[1] for r in data["series"] if r[0]=="FRED"]
    if len(codes)!=8 or set(codes)!={"DEXKOUS","DGS2","DGS10","DTWEXBGS","CPIAUCNS","UNRATE","GDPC1","PAYEMS"}:
        raise ValueError("Unexpected FRED catalog")
    summaries,gaps,rows=[],[],[]
    with closing(sqlite3.connect((folder/"fx.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)) as db:
        for code in codes:
            summary,missing,series=compare(db,code,read(macro.source(code)),date.fromisoformat(data["as_of"]))
            summaries.append(summary)
            gaps.extend(missing)
            rows.extend(series)
    out.mkdir(parents=True,exist_ok=True)
    for name,head,items in [
        ("coverage","코드 단위 시작일 최종일 관측수 원자료공란 날짜행없음 추가수정본 출처",summaries),
        ("missing","코드 기간시작일 구분 출처",gaps),
        ("series","코드 기간시작일 값 단위 버전 수집UTC 출처",rows)]:
        with (out/f"FRED-{name}.csv").open("w",encoding="utf-8-sig",newline="") as f:
            w=csv.writer(f)
            w.writerow(head.split())
            w.writerows(items)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    export(args.folder,args.output)
