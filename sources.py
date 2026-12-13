"""Supplemental public sources. The private ECOS request is isolated from public URL collection."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from email.utils import parsedate_to_datetime
import json
import math
import os
import re
import subprocess
from urllib.parse import quote, urlsplit
import xml.etree.ElementTree as ET

import fx
import trade

FEEDS = {
    "Fed": ("policy", "https://www.federalreserve.gov/feeds/press_monetary.xml"),
    "BOJ": ("policy", "https://www.boj.or.jp/en/rss/whatsnew.xml"),
    "ECB": ("policy", "https://www.ecb.europa.eu/rss/press.html"),
    "BoE": ("policy", "https://www.bankofengland.co.uk/rss/news"),
    "RBA": ("policy", "https://www.rba.gov.au/rss/rss-cb-media-releases.xml"),
    "BEA": ("policy", "https://apps.bea.gov/rss/rss.xml"),
    "Census": ("policy", "https://www.census.gov/economic-indicators/indicator.xml"),
    "BIS": ("research", "https://www.bis.org/doclist/wppubls.rss"),
    "EIA": ("research", "https://www.eia.gov/rss/todayinenergy.xml"),
    "DW": ("news", "https://rss.dw.com/rdf/rss-en-bus"),
    "BBC": ("news", "https://feeds.bbci.co.uk/news/business/rss.xml"),
}
ECB = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"
UST = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value="
TWSE = "https://openapi.twse.com.tw/v1/"
INDEX = TWSE+"indicesReport/MI_5MINS_HIST"
COMPANY = TWSE+"opendata/t187ap05_L"
ECOS = "https://ecos.bok.or.kr/api/KeyStatisticList"
COUNTRIES = dict(zip("KOR USA CHN JPN DEU IND VNM IDN CAN AUS".split(),
                     "한국 미국 중국 일본 독일 인도 베트남 인도네시아 캐나다 호주".split()))
WDI = {
    "NY.GDP.MKTP.CD": ("명목 GDP", "USD"),
    "NY.GDP.MKTP.KD.ZG": ("실질 GDP 성장률", "%"),
    "NY.GDP.PCAP.CD": ("1인당 GDP", "USD"),
    "NE.EXP.GNFS.ZS": ("GDP 대비 재화·서비스 수출", "%"),
    "NE.IMP.GNFS.ZS": ("GDP 대비 재화·서비스 수입", "%"),
    "BN.CAB.XOKA.GD.ZS": ("GDP 대비 경상수지", "%"),
    "SP.POP.TOTL": ("인구", "명"),
    "FP.CPI.TOTL.ZG": ("연간 소비자물가 상승률", "%"),
    "SL.UEM.TOTL.ZS": ("실업률(ILO 추정)", "%"),
}
CURRENCY = "USD GBP CHF JPY CNY KRW INR IDR AUD CAD MXN BRL SGD HKD PLN SEK".split()
TENORS = "1MONTH 2MONTH 3MONTH 4MONTH 6MONTH 1YEAR 3YEAR 5YEAR 7YEAR 20YEAR 30YEAR".split()


def get(url):
    proc = subprocess.run(["curl.exe" if os.name=="nt" else "curl", "-q","-fsSL","--proto","=https",
                           "--proto-redir","=https","--retry","1","--max-time","24","--max-filesize","6000000",url],
                          capture_output=True,timeout=55)
    if proc.returncode:
        raise RuntimeError("Source unavailable")
    return proc.stdout


def xml(data):
    if b"<!ENTITY" in data.upper():
        raise ValueError("Unsafe XML")
    return ET.fromstring(data)


def record(org, key, label, period, value, unit, url, yoy=None, released=None):
    value = float(value)
    if not math.isfinite(value) or (yoy is not None and not math.isfinite(yoy)):
        raise ValueError("Invalid number")
    return org, key, label, period, value, unit, url, yoy, released


def ministry(read):
    for month, url in trade.links(read(trade.INDEX).decode("utf-8-sig")):
        stamp, items = trade.parse(read(url).decode("utf-8-sig"),month)
        for key,(name,val,yoy) in items.items():
            yield record("MOTIR",key,name,str(month)[:7],val,"억 달러",url,yoy,stamp)


def key_stats(key, read):
    if key=="sample":
        parts = []
        for i in range(1,111,10):
            data = json.loads(read(f"{ECOS}/sample/json/kr/{i}/{i+9}"))["KeyStatisticList"]
            parts.extend(data["row"])
            if len(parts)>=int(data["list_total_count"]):
                break
    else:
        data = json.loads(fx.fetch(f"{ECOS}/{quote(fx.production_key(key),safe='')}/json/kr/1/200"))["KeyStatisticList"]
        parts = data["row"]
    if len(parts)!=int(data["list_total_count"]) or len(parts)<80:
        raise ValueError("Incomplete key statistics")
    for r in parts:
        label, cycle = r["KEYSTAT_NAME"], r["CYCLE"]
        if label in ("한국은행 기준금리","경제성장률(실질, 계절조정 전기대비)","소비자물가지수","실업률") or not cycle or r["DATA_VALUE"] is None:
            continue
        if re.fullmatch(r"\d{8}",cycle):
            cycle = str(date.fromisoformat(cycle))
        elif re.fullmatch(r"\d{6}",cycle):
            cycle = str(date.fromisoformat(cycle+"01"))[:7]
        elif not re.fullmatch(r"\d{4}(Q[1-4])?",cycle):
            continue
        yield record("ECOS",label,label,cycle,str(r["DATA_VALUE"]).replace(",",""),r["UNIT_NAME"] or "단위 미표기",ECOS)


def euro(read):
    for day in xml(read(ECB)).iter():
        if "time" not in day.attrib:
            continue
        for item in day:
            k = item.get("currency")
            if k in CURRENCY:
                yield record("ECB",k,"유로 대비 "+k,day.attrib["time"],item.attrib["rate"],k+"/EUR",ECB)


def treasury(read,year):
    url = UST+str(year)
    for node in xml(read(url)).findall(".//{*}properties"):
        fields = {e.tag.split("}")[-1]:e.text for e in node}
        for tenor in TENORS:
            if fields.get("BC_"+tenor):
                label = tenor.replace("MONTH","개월").replace("YEAR","년")
                yield record("UST",tenor,"미 국채 "+label,fields["NEW_DATE"][:10],fields["BC_"+tenor],"%",url)


def roc(s):
    if not re.fullmatch(r"\d{5}|\d{7}",s):
        raise ValueError("Invalid ROC date")
    return str(date.fromisoformat(str(int(s[:3])+1911)+s[3:]+("01" if len(s)==5 else "")))[:7 if len(s)==5 else 10]


def taiex(read):
    for r in json.loads(read(INDEX)):
        yield record("TWSE","TAIEX","대만 가권지수",roc(r["Date"]),r["ClosingIndex"],"포인트",INDEX)


def firms(read):
    for r in json.loads(read(COMPANY)):
        sales,old = int(r["營業收入-當月營收"]), int(r["營業收入-去年當月營收"])
        yoy = round(100*(sales/old-1),4) if old>0 else None
        yield (r["公司代號"],roc(r["資料年月"]),r["公司名稱"],r["產業別"],sales,yoy,roc(r["出表日期"]))


def world(read,code,year):
    url = ("https://api.worldbank.org/v2/country/"+";".join(COUNTRIES)+
           f"/indicator/{code}?format=json&date={year-5}:{year-1}&per_page=200")
    meta,rows = json.loads(read(url))
    if int(meta["total"])!=len(rows) or int(meta["pages"])!=1:
        raise ValueError("Incomplete World Bank data")
    label, unit = WDI[code]
    for r in rows:
        k = r["countryiso3code"]
        if r["indicator"]["id"]!=code or k not in COUNTRIES:
            raise ValueError("Unexpected WDI series")
        if r["value"] is not None:
            yield record("WB",k+"."+code,COUNTRIES[k]+" "+label,r["date"],r["value"],unit,url)


def feed(read,org):
    section,url = FEEDS[org]
    for node in xml(read(url)).findall(".//{*}item")[:30]:
        data = {e.tag.split("}")[-1]: (e.text or "").strip() for e in node}
        link = data.get("link","")
        if urlsplit(link).scheme not in ("http","https") or not urlsplit(link).hostname or not data.get("title"):
            continue
        stamp = data.get("pubDate") or data.get("date")
        if stamp and not re.match(r"\d{4}-",stamp):
            try:
                stamp=parsedate_to_datetime(stamp).isoformat()
            except ValueError:
                stamp=None
        yield section,org,link," ".join(data["title"].split())[:400],stamp


def batches(today,key,read=get):
    jobs = {"MOTIR":lambda:ministry(read), "ECOS":lambda:key_stats(key,read),
            "ECB":lambda:euro(read), "UST":lambda:treasury(read,today.year),
            "TWSE":lambda:taiex(read), "companies":lambda:firms(read)}
    jobs.update({"feed."+org:lambda o=org:feed(read,o) for org in FEEDS})
    def load(pair):
        name, func = pair
        try:
            rows = list(func())
            return name, rows, None if rows else "empty"
        except Exception as error:
            return name, [], type(error).__name__
    with ThreadPoolExecutor(max_workers=4) as pool:
        yield from pool.map(load,jobs.items())
    # Avoid concurrent load on the World Bank API.
    for code in WDI:
        yield load(("WB."+code,lambda:world(read,code,today.year)))
