"""Build an offline explorer from a verified, read-only snapshot."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import history
import snapshot

ROOT=Path(__file__).parent
LATEST="economy-explorer.html"


def series(db,summary,detail,org,key,mode):
    if org=="ECOS":
        return {p:r[0] for p,r in detail[key][1].items()}
    table=next((t for t in ("rates","indicators","macro","asia") if key in summary[t]),None)
    if table:
        field="day" if table in ("rates","indicators") else "start"
        rows=db.execute(f"SELECT {field},value FROM {table} WHERE series=? ORDER BY {field},revision",(key,))
    else:
        rows=db.execute("""SELECT period,value FROM economic
            WHERE org=? AND code=? ORDER BY period,revision""",(org,key))
    result={}
    for p,v in rows:
        if mode=="월간":
            p=p[:7]
        elif mode=="분기" and "Q" not in p:
            p=p[:4]+"Q"+str((int(p[5:7])-1)//3+1)
        result[p]=v
    return result


def extract(folder):
    if snapshot.verify(folder,False)!=json.loads((folder/"verified.json").read_bytes()):
        raise ValueError("Unverified snapshot")
    summary=json.loads((folder/"summary.json").read_bytes())
    coverage=json.loads((folder/"coverage.json").read_bytes())
    detail={}
    data={}
    with closing(sqlite3.connect((folder/"fx.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)) as db:
        catalog=list(history.inventory(db,coverage,summary,detail))
        for org,key,label,unit,mode,first,last,count,gaps,url in catalog:
            points=series(db,summary,detail,org,key,mode)
            if len(points)!=count or key in data:
                raise ValueError("Unexpected period collision")
            data[key]=dict(org=org,label=label,unit=unit.strip(),mode=mode,url=url,points=points)
        first,last=db.execute("SELECT min(period),max(period) FROM economic WHERE org='ECOS' AND code=?",
                              (history.ANNUAL,)).fetchone()
        annual=history.annual_rows(db,int(first),int(last))
        data["FX_AVG"]=dict(org="ECOS",label="원·달러 매매기준율 연평균",unit=annual[0][2],
                            mode="연간",url=annual[0][4],points={p:v for p,v,*_ in annual})
    return dict(asof=summary["as_of"],version=folder.name,data=data)


def render(dataset):
    payload=json.dumps(dataset,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    template=(ROOT/"explore.html").read_text(encoding="utf8")
    engine=(ROOT/"query.js").read_text(encoding="utf8")
    html=template.replace("/*ENGINE*/",engine).replace("/*PAYLOAD*/",payload.replace("<",r"\u003c"))
    return html.encode("utf8")


def build(folder,out):
    content=render(extract(folder))
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open("xb") as f:
        f.write(content)


def refresh(folder,dest):
    import os
    import tempfile
    dataset=extract(folder)
    if len(dataset["data"])!=232 or dataset["version"]!=folder.name:
        raise ValueError("Incomplete explorer")
    content=render(dataset)
    dest.mkdir(parents=True,exist_ok=True)
    target=dest/LATEST
    if target.exists() and target.read_bytes()==content:
        return
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        stage=Path(tmp)/LATEST
        stage.write_bytes(content)
        if stage.read_bytes()!=content:
            raise ValueError("Explorer write failed")
        os.replace(stage,target)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("snapshot",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    build(args.snapshot,args.output)
