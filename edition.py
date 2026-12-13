"""Create a private writing packet and proof PDFs from a verified snapshot."""
import hashlib
from datetime import datetime, date
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from urllib.parse import urlsplit

import snapshot
import explore
from statistics import median
from datetime import timedelta


def baseline(points,period,years,monthly=False):
    """Prior observations only. Monthly comparisons use the same calendar month."""
    day=date.fromisoformat(period+("-01" if monthly else ""))
    start=snapshot.fx.macro.shift(day.replace(day=1),-12*years)
    if not monthly:
        start=start.replace(day=min(day.day,(snapshot.fx.macro.shift(start,1)-timedelta(days=1)).day))
    lo=str(start)[:len(period)]
    sample=sorted((d,v) for d,v in points.items() if lo<=d<period
                  and (not monthly or d[5:7]==period[5:7]))
    if monthly:
        if len(sample)!=years:
            return None
    elif len(sample)<200*years or sample[0][0]>str(start+timedelta(days=14)):
        return None
    values=[v for d,v in sample]
    return dict(first=sample[0][0],last=sample[-1][0],count=len(values),
                median=round(median(values),5),minimum=min(values),maximum=max(values))


def enrich(packet,dataset):
    if (packet["version"],packet["date"])!=(dataset["version"],dataset["asof"]):
        raise ValueError("Different explorer and packet versions")
    data=dataset["data"]
    if len(data)!=232 or len(packet["external"])!=5:
        raise ValueError("Incomplete long-run inputs")
    ten,two=data["DGS10"]["points"],data["DGS2"]["points"]
    spread={d:round(100*(ten[d]-two[d]),2) for d in ten.keys() & two.keys()}
    notes=["장기 비교 기준은 최신 관측일을 제외한 직전 5년과 10년의 관측일입니다."]
    context={}
    for key,label,unit,points,codes in [
            ("fx","원·달러 매매기준율","원",data["731Y001/0000001"]["points"],["731Y001/0000001"]),
            ("spread","미 국채 10년물과 2년물의 금리 차","bp",spread,["DGS10","DGS2"])]:
        day,value=packet["charts"][key][-1]
        if max(points)!=day or points[day]!=value:
            raise ValueError("Market basis mismatch")
        stats={str(n):baseline(points,day,n) for n in (5,10)}
        context[key]=dict(period=day,value=value,unit=unit,prior_years=stats,
                          sources=[data[k]["url"] for k in codes])
        for n,s in stats.items():
            if s:
                notes.append(f"{label}({day}) {value:,.2f}{unit}. 직전 {n}년 중앙값 "
                             f"{s['median']:,.2f}{unit}, 범위 {s['minimum']:,.2f}~{s['maximum']:,.2f}{unit} "
                             f"({s['first']}~{s['last']}, {s['count']:,}일).")
    for item in packet["external"]:
        series=data[item["label"]]
        points=series["points"]
        p=item["period"]
        if series["unit"]!=item["unit"].strip() or max(points)!=p:
            raise ValueError("External series mismatch")
        item["previous_year_same_month"]=points.get(str(int(p[:4])-1)+p[4:])
        item["previous_five_same_months"]=baseline(points,p,5,True)
    packet["external_note"]+=" previous_five_same_months는 직전 5개 연도의 같은 달만 비교한 통계입니다. 자료가 부족하면 비교를 생략합니다."
    packet["long_term"]=context
    packet["brief"]+="\n\n"+"\n".join(notes)


def validate_latest(data,today):
    if not snapshot.VERSION.fullmatch(data["version"]) or data["date"]!=today.isoformat():
        raise ValueError("Wrong snapshot date")
    for key in ("fx","spread"):
        days=[date.fromisoformat(day) for day,_ in data["charts"][key]]
        if len(days)<2 or days!=sorted(set(days)) or not 0<=(today-days[-1]).days<=7:
            raise ValueError("Invalid market dates")


def replace_checked(folder,name,content):
    path=folder/name
    path.write_bytes(content)
    remote="economy:editorial/"+name
    snapshot.rclone("copyto",str(path),remote,"--ignore-times")
    if snapshot.rclone("cat",remote).encode("utf8")!=content:
        raise ValueError("Editorial head mismatch")


def promote(folder,data,content,today):
    validate_latest(data,today)
    if json.loads(content)!=json.loads(json.dumps(data)):
        raise ValueError("Wrong packet")
    replace_checked(folder,"economy-latest.txt",content)
    gate=dict(status="ready",version=data["version"],date=data["date"],
              sha256=hashlib.sha256(content).hexdigest())
    replace_checked(folder,"economy-status.txt",json.dumps(gate).encode())


def external_indicators(rows):
    labels={"수출금액지수","수입금액지수","수출물가지수","수입물가지수","경상수지"}
    return [dict(source="한국은행 ECOS",label=r[2],period=r[3],value=r[4],unit=r[5],url=r[6])
            for r in rows if r[0]=="ECOS" and r[2] in labels]


def packet(folder, version):
    data = json.loads((folder/"coverage.json").read_bytes())
    if data["missing"]:
        raise ValueError("Incomplete collection")
    with sqlite3.connect((folder/"fx.sqlite3").resolve().as_uri()+"?mode=ro",uri=True) as db:
        def recent(table,key):
            return dict(db.execute(f"""WITH ranked AS (
                SELECT day,value,row_number() OVER(PARTITION BY day ORDER BY revision DESC) AS pos
                FROM {table} WHERE series=?)
                SELECT day,value FROM ranked WHERE pos=1 ORDER BY day DESC LIMIT 6""",(key,)))
        fx = recent("rates","731Y001/0000001")
        a,b = recent("indicators","DGS10"),recent("indicators","DGS2")
    days = sorted(a.keys() & b.keys())
    charts = dict(fx=sorted(fx.items()),spread=[(day,round(100*(a[day]-b[day]),2)) for day in days])
    if any(len(rows)<2 for rows in charts.values()):
        raise ValueError("Insufficient observations")
    return dict(version=version,date=data["as_of"],charts=charts,
                external=external_indicators(data["series"]),
                external_note="금액지수와 물가지수는 기준년 대비 지수이며 경상수지는 무역수지와 다릅니다.",
                rate_units="미 국채 10년물과 2년물은 연 %, spread는 10년물에서 2년물을 차감한 bp",
                rates_10y=a,rates_2y=b,
                brief=(folder/"brief.txt").read_text(encoding="utf8"))


def check(issue,version):
    if issue["version"]!=version or not issue["editions"]:
        raise ValueError("Wrong edition")
    for kind,pages in issue["editions"].items():
        if kind not in ("Daily","Weekly") or not 1<=len(pages)<=8:
            raise ValueError("Invalid edition")
        for title,lead,graph,sections,note,source,url in pages:
            if (graph not in ("fx","spread") or not sections or
                    urlsplit(url).scheme!="https" or not urlsplit(url).hostname):
                raise ValueError("Invalid page")


def render(dest,kind,pages,data):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.pdfbase import pdfmetrics as fonts
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib.colors import HexColor
    for f,suffix in (("Body",""),("Head","Bold")):
        fonts.registerFont(TTFont(f,"/usr/share/fonts/truetype/nanum/NanumGothic"+suffix+".ttf"))
    pdf=Canvas(str(dest),pagesize=(595,842),invariant=True)
    pdf.setTitle(pages[0][0])
    ink,accent="#142f43","#006c67"
    def text(x,y,s,size=11,font="Body",color=ink):
        if fonts.stringWidth(s,font,size)>556-x:
            raise ValueError("Overflow")
        pdf.setFillColor(HexColor(color))
        pdf.setFont(font,size)
        pdf.drawString(x,842-y,s)
    def block(y,s):
        line=""
        for word in s.split():
            candidate=(line+" "+word).strip()
            if fonts.stringWidth(candidate,"Body",11.5)>511:
                text(40,y,line,11.5)
                y+=18
                line=word
            else:
                line=candidate
        text(40,y,line,11.5)
        return y+36
    for i,(title,lead,key,sections,note,source,url) in enumerate(pages,1):
        text(40,52,f"ECONOMY   /   {kind.upper()}      {data['date']}     시범호     {i} / {len(pages)}",11,"Head",accent)
        text(40,103,title,22,"Head")
        text(40,138,lead,12,"Head",accent)
        rows=data["charts"][key]
        caption=dict(fx="원·달러 매매기준율 (원)   |   막대는 기간 최저치 대비 차이",
                     spread="미 국채 10년물과 2년물의 금리 차 (bp)")
        text(40,185,caption[key],10,"Head",accent)
        low=min(v for _,v in rows) if key=="fx" else 0
        high=max(v for _,v in rows)
        low=min(low,min(v for _,v in rows))
        scale=300/(max(high,0)-low or 1)
        base=135+(max(0,-low)*scale)
        for j,(day,v) in enumerate(rows):
            y=213+135*j/len(rows)
            text(40,y,day,9)
            pdf.setFillColor(HexColor(accent))
            pdf.rect(base,842-y,(v-max(low,0))*scale,9,fill=1,stroke=0)
            text(460,y,f"{v:,.1f}",10,"Head")
        y=387
        for heading,body in sections:
            text(40,y,heading,14,"Head",accent)
            y=block(y+24,body)
        if y>752:
            raise ValueError("Page overflow")
        text(40,759,note,9)
        text(40,790,source,9,"Head",accent)
        pdf.linkURL(url,(40,45,550,65))
        pdf.showPage()
    pdf.save()
    raw=subprocess.check_output(["pdftotext",str(dest),"-"],stderr=subprocess.DEVNULL).decode()
    if any("".join(page[0].split()) not in "".join(raw.split()) for page in pages):
        raise ValueError("Text mismatch")


def transfer(file,target):
    snapshot.rclone("copyto",str(file),target,"--immutable")
    copy=file.with_suffix(".check")
    snapshot.rclone("copyto",target,str(copy),"--ignore-times")
    if copy.read_bytes()!=file.read_bytes():
        raise ValueError("Round trip failed")
    return hashlib.sha256(file.read_bytes()).hexdigest()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        if os.environ.get("EDITORIAL_ACTION")=="begin":
            replace_checked(folder,"economy-status.txt",b'{"status":"pending"}')
            return
        print("Checking snapshot",flush=True)
        version=snapshot.restore("economy:production",folder,False)
        data=packet(folder,version)
        promoting=os.environ.get("EDITORIAL_ACTION")=="promote"
        if promoting:
            dataset=explore.extract(folder)
            dataset["version"]=version
            enrich(data,dataset)
            validate_latest(data,datetime.now(snapshot.fx.KST).date())
            viewer=explore.render(dataset)
            data["explorer_sha256"]=hashlib.sha256(viewer).hexdigest()
        root="economy:editorial/"+version+"/"
        path=folder/("packet-v4.txt" if promoting else "packet-v3.txt")
        path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8",newline="\n")
        transfer(path,root+path.name)
        if promoting:
            replace_checked(folder,explore.LATEST,viewer)
            promote(folder,data,path.read_bytes(),datetime.now(snapshot.fx.KST).date())
        print("Writing packet verified",flush=True)
        if os.environ.get("PROOF")!="true":
            return
        manuscript=snapshot.rclone("cat",root+"manuscript.json")
        issue=json.loads(manuscript)
        check(issue,version)
        target=root+"proofs/"+hashlib.sha256(manuscript.encode()).hexdigest()+"/"
        digests={}
        for kind,pages in issue["editions"].items():
            path=folder/(kind+".pdf")
            render(path,kind,pages,data)
            digests[path.name]=transfer(path,target+path.name)
            print("PDF verified",flush=True)
        marker=folder/"verified.json"
        marker.write_text(json.dumps(digests),encoding="utf8")
        transfer(marker,target+marker.name)


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit("Proof stopped: "+type(error).__name__) from None
