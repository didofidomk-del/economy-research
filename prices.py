"""Official monthly headline YoY series. No extrapolation across index bases."""
from datetime import date, datetime, UTC
from decimal import Decimal
import io
import json
import math
import os
import re
import subprocess
from xml.etree import ElementTree as ET
import zipfile

import macro
import sources

DGBAS="https://ws.dgbas.gov.tw/001/Upload/463/relfile/10315/2729/"
NBS="https://data.stats.gov.cn/dg/website/"
ROOT="fc982599aa684be7969d7b90b1bd0e84"
# Category, national aggregate and the applicable CPI classification window.
TABLES=[
    ("CN_CPI","5c7452825c7c4dcba391db5ca7f335c5","53180dfb9c14411ba4b762307c85920c","202601",None),
    ("CN_CPI","809d2522b0fe4be89142650341b19083","4ae9047687934a6390984c21d6ddab96","202101","202512"),
    ("CN_CPI","9d4eec43537742a7ab5d63db97fa2f51","e5c318ffdbbc4d38898e52b52267eb25","201601","202012"),
    ("CN_CPI","954cfd7597e34b919ec71caf6aeead51","4c1065dd4e984b25a21190c843551697","198301","201512"),
    ("CN_PPI","60e8b361f11c4a878c652a6487a25561","150633e52b9a470a9a9fd1b296dd6c5b","198301",None)]
FIRST={"CN_CPI":"199801","CN_PPI":"199301","TW_CPI":"196001","TW_PPI":"202201"}


def request(payload):
    url=NBS+"publicrelease/web/external/stream/esData"
    proc=subprocess.run(["curl.exe" if os.name=="nt" else "curl","-q","-fsS","--proto","=https",
                         "--max-time","45","--max-filesize","5000000","--retry","2",
                         "-H","Content-Type: application/json","--data-binary","@-",url],
                        input=json.dumps(payload).encode(),capture_output=True,timeout=150,check=True)
    return json.loads(proc.stdout)


def china(code,end,post=request):
    label={"CN_CPI":"居民消费价格指数","CN_PPI":"工业生产者出厂价格指数"}[code]
    for key,cid,indicator,start,stop in TABLES:
        if key!=code or start>end:
            continue
        stop=min(stop or end,end)
        result=post(dict(cid=cid,indicatorIds=[indicator],daCatalogId="",
                         das=[dict(text="全国",value="000000000000")],showType="1",
                         dts=[start+"MM-"+stop+"MM"],rootId=ROOT))
        if not result["success"]:
            raise ValueError("NBS request failed")
        for item in result["data"]:
            month=item["code"][:6]
            r,=item["values"]
            if (item["code"]!=month+"MM" or not start<=month<=stop or
                    (r["catalogid"],r["_id"],r["da"],r["i_showname"].strip())!=
                    (cid,indicator,"000000000000",label+" (上年同月=100)")):
                raise ValueError("Wrong NBS aggregate or basis")
            if r["value"] not in ("",None):
                yield month,float(Decimal(r["value"])-100),NBS+"page.html#/pc/national/monthData"


def taiwan(code,read=sources.get):
    name={"TW_CPI":"消費者物價指數","TW_PPI":"生產者物價指數"}[code]
    url=DGBAS+code[3:].lower()+"spl.ods"
    with zipfile.ZipFile(io.BytesIO(read(url))) as z:
        if z.getinfo("content.xml").file_size>12_000_000:
            raise ValueError("Unexpected ODS size")
        root=sources.xml(z.read("content.xml"))
    sheet,=[t for t in root.findall(".//{*}table") if t.get("{urn:oasis:names:tc:opendocument:xmlns:table:1.0}name")=="年增率"]
    if name+"年增率" not in "".join(sheet.itertext()):
        raise ValueError("Unexpected price series")
    header=False
    for row in sheet.findall(".//{*}table-row"):
        cells=["".join(c.itertext()).strip() for c in row[:13]]
        if not cells:
            continue
        if cells[0]=="民國年":
            header=cells[1:]==[f"{i}月" for i in range(1,13)]
        elif header and cells[0].isdigit():
            for i,v in enumerate(cells[1:],1):
                if v:
                    if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?",v):
                        raise ValueError("Invalid monthly rate")
                    yield f"{int(cells[0])+1911}{i:02}",float(v),url


def validated(code,rows,end):
    first=date.fromisoformat(FIRST[code]+"01")
    values={}
    for month,v,url in rows:
        day=date.fromisoformat(month+"01")
        if day>end:
            continue
        if day in values or day<first or not math.isfinite(v) or v< -100:
            raise ValueError("Invalid price history")
        values[day]=(v,url)
    if not values or max(values)!=end or len(values)!=(end.year-first.year)*12+end.month-first.month+1:
        raise ValueError("Incomplete monthly history: "+code)
    return values


def apply(db,old,releases,full,read=sources.get,post=request):
    stamp=datetime.now(UTC).isoformat()
    for code in FIRST:
        current={day:(v,url) for k,day,v,url in releases if k==code}
        end=max(current)
        if code.startswith("TW"):
            values=validated(code,taiwan(code,read),end)
        elif full:
            values=validated(code,china(code,end.strftime("%Y%m"),post),end)
        else:
            values=current
        if values[end][0]!=current[end][0]:
            raise ValueError("Latest release mismatch: "+code)
        for day,(v,url) in sorted(values.items()):
            revision,prior,_=old[code].get(day,(0,None,None))
            if v!=prior:
                db.execute("INSERT INTO asia VALUES(?,?,?,?,?,?,NULL,?)",
                           (code,str(day),revision+1,v,"YoY %",url,stamp))
    if full:
        db.execute("CREATE TABLE IF NOT EXISTS price_backfills(collected TEXT PRIMARY KEY)")
        db.execute("INSERT INTO price_backfills VALUES(?)",(stamp,))
