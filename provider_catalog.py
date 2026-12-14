"""Read public dataflow and series metadata, without fetching observations."""
from datetime import datetime,UTC
from collections import Counter
import io
import re
import csv
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import zipfile

import sources

FLOW={
 "IMF":"https://api.imf.org/external/sdmx/2.1/dataflow/all/all/latest?references=none",
 "OECD":"https://sdmx.oecd.org/public/rest/dataflow/all/all/latest?references=none",
 "BIS":"https://stats.bis.org/api/v1/dataflow/all/all/latest?references=none",
}
BOJ="https://www.stat-search.boj.or.jp/api/v1/getMetadata?format=json&lang=en&db="
DATABASES=[f"{k}{i:02}" for k,n in dict(IR=4,FM=9,PS=2,MD=14,LA=5,BS=2,OB=2,PR=4,PF=2,BP=1).items()
           for i in range(1,n+1)]+["FF","CO","BIS","DER","OT"]


def download(url):
    return subprocess.run(["curl.exe" if os.name=="nt" else "curl","-q","-fsSL","--compressed",
        "--proto","=https","--proto-redir","=https","--max-time","80","--max-filesize","160000000",url],
        check=True,capture_output=True,timeout=90).stdout


def flows(org,body):
    seen=set()
    for x in sources.xml(body).findall(".//{*}Dataflow"):
        key=(x.attrib["agencyID"],x.attrib["id"],x.attrib["version"])
        names={n.get("{http://www.w3.org/XML/1998/namespace}lang",""):n.text for n in x.findall("{*}Name")}
        if key in seen or not names:
            raise ValueError("Invalid dataflow")
        seen.add(key)
        yield (org,*key,names.get("en") or next(iter(names.values())),FLOW[org])
    if not seen:
        raise ValueError("Empty dataflow list")


def boj(code,body):
    obj=json.loads(body)
    if obj["STATUS"]!=200 or obj["DB"]!=code:
        raise ValueError("Wrong BOJ database")
    seen={}
    for r in obj["RESULTSET"]:
        k=r["SERIES_CODE"]
        if not k:
            continue
        basis=tuple(r[f] for f in ("UNIT","FREQUENCY","START_OF_THE_TIME_SERIES",
                                   "END_OF_THE_TIME_SERIES","LAST_UPDATE"))
        if k in seen:
            if seen[k]!=basis:
                raise ValueError("Conflicting BOJ metadata")
            continue
        seen[k]=basis
        yield (code,k,r["NAME_OF_TIME_SERIES"],r["UNIT"],r["FREQUENCY"],r["START_OF_THE_TIME_SERIES"],
               r["END_OF_THE_TIME_SERIES"],r["LAST_UPDATE"],BOJ+code)
    if not seen:
        raise ValueError("No series")


def safe(row):
    return ["'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v for v in row]


def build(target,get=download,delay=4):
    target=Path(target)
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder=Path(tmp)
        counts={}
        with (folder/"dataflows.csv").open("w",encoding="utf-8-sig",newline="") as f:
            w=csv.writer(f)
            w.writerow(["포털","제공자","통계표 코드","버전","통계표명","출처"])
            for org,url in FLOW.items():
                rows=list(flows(org,get(url)))
                counts[org]=len(rows)
                w.writerows(map(safe,rows))
        with (folder/"BOJ-series.csv").open("w",encoding="utf-8-sig",newline="") as f:
            w=csv.writer(f)
            w.writerow(["DB","계열 코드","계열명","단위","주기","시작","끝","갱신일","출처"])
            for code in DATABASES:
                rows=list(boj(code,get(BOJ+code)))
                counts["BOJ."+code]=len(rows)
                w.writerows(map(safe,rows))
                time.sleep(delay)
        with zipfile.ZipFile(target,"x",compression=zipfile.ZIP_DEFLATED) as z:
            for f in folder.iterdir():
                z.write(f,f.name)
            z.writestr("counts.json",json.dumps(dict(created=datetime.now(UTC).isoformat(),counts=counts)))
        return counts


def profile(archive,target,year):
    """Separate portal dataflows from BOJ series and flag activity, never infer retirement."""
    counts=Counter()
    with zipfile.ZipFile(archive) as z:
        with io.TextIOWrapper(z.open("dataflows.csv"),encoding="utf-8-sig") as f:
            rows=csv.reader(f)
            next(rows)
            for portal,agency,*_ in rows:
                counts[portal,agency.split(".")[0],"통계표","해당 없음"]+=1
        with io.TextIOWrapper(z.open("BOJ-series.csv"),encoding="utf-8-sig") as f:
            rows=csv.reader(f)
            next(rows)
            for code,key,name,unit,freq,start,end,updated,url in rows:
                if not re.fullmatch(r"[0-9]{8}",updated):
                    flag="갱신일 미상"
                elif int(updated[:4])>year:
                    flag="날짜 확인 필요"
                elif int(updated[:4])==year:
                    flag=f"{year}년 갱신"
                else:
                    flag="과거 갱신"
                counts["BOJ",code,freq,flag]+=1
    with Path(target).open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(["포털","제공기관 또는 DB","구분·주기","최종 갱신 기준","건수"])
        for key,n in sorted(counts.items()):
            w.writerow(safe([*key,n]))
    return counts


PILOT={"IMF":["WEO","CPI"],"OECD":["DSD_STES@DF_CLI"],"BIS":["WS_DSR","WS_EER","WS_TC"]}


def dimensions(doc,ref):
    structure,=[x for x in sources.xml(doc).findall(".//{*}DataStructure")
                if all(x.get(k)==ref[k] for k in ("id","agencyID","version"))]
    raw=structure.findall(".//{*}DimensionList/{*}Dimension")
    dims=sorted((int(x.attrib["position"]),x.attrib["id"]) for x in raw)
    if (not dims or dims[0][0] not in (0,1) or len(set(k for _,k in dims))!=len(dims)
            or [i for i,_ in dims]!=list(range(dims[0][0],dims[0][0]+len(dims)))):
        raise ValueError("Invalid dimension order")
    return [k for _,k in dims]


def structure_catalog(target,get=download):
    rows=[]
    for org,keys in PILOT.items():
        flows=sources.xml(get(FLOW[org])).findall(".//{*}Dataflow")
        for key in keys:
            flow,=[f for f in flows if f.get("id")==key]
            ref=flow.find("{*}Structure/{*}Ref").attrib
            fields=[ref[k] for k in ("agencyID","id","version")]
            if not all(re.fullmatch(r"[A-Za-z0-9_@.-]+",k) and k not in (".","..") for k in fields):
                raise ValueError("Invalid structure reference")
            url=FLOW[org].split("dataflow/")[0]+"datastructure/"+"/".join(fields)+"?references=none"
            order=dimensions(get(url),ref)
            rows.append([org,key,flow.attrib["version"],*fields,len(order),".".join(order),url])
    with Path(target).open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(["포털","통계표","버전","제공자","구조 코드","구조 버전","차원 수","조회 키 순서","공식 구조 URL"])
        w.writerows(map(safe,rows))


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("archive",type=Path)
    parser.add_argument("--structures",action="store_true")
    args=parser.parse_args()
    path=args.archive
    if args.structures:
        structure_catalog(path)
        raise SystemExit(0)
    build(path)
    profile(path,path.with_suffix(".csv"),datetime.now(UTC).year)
