"""Collect report inputs into the private snapshot."""
import hashlib
import html
import json
import sqlite3
from contextlib import closing
from datetime import datetime, UTC

import sources
import fx

FILES = ("coverage.json", "desk.html")
SCHEMAS = {
    "economic": ("org,code,indicator,period,value REAL,unit,url,yoy REAL,released", "org,code,period"),
    "companies": ("ticker,period,company,industry,sales INTEGER,yoy REAL,released,url", "ticker,period"),
    "documents": ("section,org,url,title,released", "org,url"),
}


def save(db, table, rows, stamp):
    fields, keys = SCHEMAS[table]
    db.execute(f"""CREATE TABLE IF NOT EXISTS {table}
        ({fields}, collected TEXT, revision INTEGER, PRIMARY KEY({keys},revision))""")
    indices = [fields.split(",").index(k) for k in keys.split(",")]
    where = " AND ".join(k+"=?" for k in keys.split(","))
    for row in rows:
        old = db.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY revision DESC LIMIT 1",
                         tuple(row[i] for i in indices)).fetchone()
        if old and old[:-2] == row:
            continue
        values = (*row, stamp, old[-1]+1 if old else 1)
        db.execute(f"INSERT INTO {table} VALUES ({','.join('?' for _ in values)})", values)


def base(info):
    for group in ("rates","indicators","macro","asia"):
        for k,r in info[group].items():
            org = ("NBS" if k.startswith("CN_") else "DGBAS") if group=="asia" else (
                "ECOS" if "/" in k else "FRED")
            label = r.get("label") or (fx.INDICATORS[k][2] if group=="indicators" else "원/달러 환율")
            yield sources.record(org,k,label,r.get("day") or r["period"],
                                 r.get("value",r.get("yoy_pct")),r.get("unit","전년비 %" if group=="asia" else "KRW/USD"),
                                 r.get("source") or fx.SOURCES[k],r.get("yoy_pct") if group!="asia" else None)


def render(data):
    esc = lambda v: html.escape(str(v)) if v is not None else "—"
    def link(url,title):
        return f'<a href="{esc(url)}" rel="noreferrer">{esc(title)}</a>'
    def table(title,columns,rows):
        return ("<h2>"+title+"</h2><div><table><thead><tr>"+
                "".join("<th>"+s+"</th>" for s in columns.split())+"</tr></thead><tbody>"+
                "".join("<tr>"+"".join("<td>"+s+"</td>" for s in row)+"</tr>" for row in rows)+
                "</tbody></table></div>")
    out = ['''<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>경제 리포트 자료실</title>
<style>body{max-width:1080px;margin:auto;padding:3vw;background:#f4f7fa;color:#17304b;font:16px/1.6 system-ui}
h2{margin-top:40px}a{color:#006865}div{overflow:auto;max-height:520px}table{border-collapse:collapse;
background:white;width:100%;font-variant-numeric:tabular-nums}td,th{padding:9px;text-align:left;border-bottom:1px solid #dde5ed}
th{background:#183451;color:white;position:sticky;top:0}td:first-child{white-space:nowrap}</style>
<h1>경제 리포트 자료실</h1>''',
           f"{esc(data['as_of'])} · {len(data['sources'])}개 수집처 · {len(data['series'])}개 계열 · ",
           link("charts.html","기본 지표 차트"),"<p>"+esc(" · ".join(data["sources"]))+"</p>",
           "<p>수집 실패 "+esc(", ".join(data["missing"]) or "없음")+" · — 는 미제공 또는 해당 없음</p>"]
    def metrics(rows):
        for org,k,label,period,val,unit,url,yoy,_ in rows:
            yield [esc(period),link(url,label),f"{val:,.5f}".rstrip("0").rstrip("."),esc(unit),
                   f"{yoy:+.2f}" if yoy is not None else "—",esc(org)]
    columns = "기준기간 지표 값 단위 전년비(%) 기관"
    out.append(table("한국 수출입 · 산업통상부"+(" (국내 저장본)" if data["trade_mirror"] else ""),columns,metrics(data["trade"])))
    for key,title in [("policy","정책·통계 발표"),("research","연구·분석"),("news","경제 뉴스")]:
        out.append(table(title,"발표일 출처 원문",(
            [esc(stamp[:10] if stamp else None),esc(org),link(url,name)]
            for section,org,url,name,stamp in data["documents"] if section==key)))
    out.append(table("시장·거시경제 · 계열별 최신 관측",columns,
                     metrics(r for r in data["series"] if r[0]!="MOTIR")))
    out.append(table("대만 상장사 월매출 · "+link(sources.COMPANY,"TWSE"),"기준월 코드 기업 업종 전년비(%)",
                     ([esc(p),esc(k),esc(n),esc(i),esc(y)] for k,p,n,i,y in data["firms"])))
    return "".join(out)+"</html>"


def update(folder,key,mirror=None):
    info = json.loads((folder/"summary.json").read_bytes())
    today = datetime.fromisoformat(info["as_of"]).date()
    latest = {(r[0],r[1]):r for r in base(info)}
    docs, firms, trade, missing = {}, {}, [], {}
    with closing(sqlite3.connect(folder/"fx.sqlite3")) as db, db:
        db.execute("BEGIN")
        mirrored = False
        for name,rows,error in sources.batches(today,key):
            if name=="MOTIR" and error and mirror:
                rows = mirror(today)
                mirrored = True
                error = None
            if error:
                missing[name] = error
                print("Unavailable source:",name,error)
                continue
            stamp = datetime.now(UTC).isoformat()
            if name=="companies":
                save(db,"companies",[(*r,sources.COMPANY) for r in rows],stamp)
                firms.update({r[:2]:(*r[:4],r[5]) for r in rows})
            elif name.startswith("feed."):
                save(db,"documents",rows,stamp)
                docs.update({r[1:3]:r for r in rows})
            else:
                save(db,"economic",rows,stamp)
                for r in rows:
                    if r[:2] not in latest or latest[r[:2]][3]<r[3]:
                        latest[r[:2]]=r
                    if name=="MOTIR":
                        trade.append(r)
        orgs = sorted({k[0] for k in latest} | {k[0] for k in docs})
        if (len(orgs)<15 or len(latest)<150 or not firms or not trade or
                {r[0] for r in docs.values()} != {"policy","news","research"}):
            raise ValueError("Incomplete report coverage")
        data = dict(as_of=info["as_of"],sources=orgs,missing=missing,trade_mirror=mirrored,
                    columns={t:f.split(",") for t,(f,_) in SCHEMAS.items()},
                    firm_columns=["ticker","period","company","industry","yoy"],
                    series=list(latest.values()),trade=trade,firms=list(firms.values()),
                    documents=sorted(docs.values(),key=lambda r:r[-1] or "",reverse=True))
        db.execute("CREATE TABLE IF NOT EXISTS artifacts(name TEXT PRIMARY KEY,digest TEXT)")
        for name,body in zip(FILES,[json.dumps(data,ensure_ascii=False),render(data)]):
            content=body.encode("utf8")
            (folder/name).write_bytes(content)
            db.execute("INSERT OR REPLACE INTO artifacts VALUES (?,?)",(name,hashlib.sha256(content).hexdigest()))
