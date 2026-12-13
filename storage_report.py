"""Inventory the project backup area using only remote file metadata."""
from collections import Counter
from datetime import UTC,datetime,timedelta
import json
import os
from pathlib import Path
import tempfile

import snapshot
import vault


def inventory(files,today):
    totals=Counter()
    versions={}
    for item in files:
        path=item["Path"]
        size=int(item["Size"])
        if size<0:
            raise ValueError("Unknown size")
        parts=path.split("/")
        if len(parts)!=2 or not snapshot.VERSION.fullmatch(parts[0]):
            totals["other"]+=size
            continue
        version,name=parts
        versions.setdefault(version,{})[name]=size
    daily=Counter()
    monthly=Counter()
    latest=None
    count=0
    for version,files in sorted(versions.items()):
        day=datetime.strptime(version[:14],"%Y%m%d%H%M%S").replace(tzinfo=UTC).astimezone(snapshot.fx.KST).date()
        size=sum(files.values())
        if vault.MARK in files and set(vault.FILES)<=files.keys():
            totals["recovery"]+=files[vault.PACK]
            totals["parquet"]+=sum(files[k] for k in vault.columns.FILES)
            totals["metadata"]+=size-sum(files[k] for k in vault.FILES)
            daily[day]+=size
            monthly[str(day)[:7]]+=size
            latest=version
            count+=1
        elif "verified.json" in files:
            totals["legacy"]+=size
        else:
            totals["uncommitted"]+=size
    completed=[today-timedelta(days=i) for i in range(1,29)]
    forecast=None
    if daily and all(d in daily for d in completed):
        forecast={str(year):round(sum(daily[d] for d in completed)/28*365*year) for year in (1,3,5)}
    return dict(total_bytes=sum(totals.values()),categories=dict(totals),compact_versions=count,
                latest=latest,monthly_bytes=dict(monthly),forecast=forecast)


def report(root,remote):
    raw=snapshot.rclone("lsjson",remote,"-R","--files-only","--no-modtime","--no-mimetype")
    today=datetime.now(snapshot.fx.KST).date()
    result=inventory(json.loads(raw),today)
    def mb(n):return f"{n/1_000_000:,.3f} MB"
    lines=[f"경제 DB 보관 현황 · {today}",f"운영 백업 폴더 합계  {mb(result['total_bytes'])}"]
    for k,label in [("legacy","기존 버전"),("recovery","압축 복구 자료"),("parquet","분석용 Parquet"),
                    ("metadata","검증 정보"),("uncommitted","미완료 업로드"),("other","기타")]:
        lines.append(f"{label}  {mb(result['categories'].get(k,0))}")
    if result["latest"]:
        m=vault.metadata(remote,result["latest"])
        kind="기준본" if not m["base"] else "누적 변경분"
        lines.extend(["",f"최근 저장  {kind} · {mb(m['stored_bytes'])} (검증 정보 제외)",
                      f"복원 후 SQLite  {mb(m['db_bytes'])}",f"버전  {result['latest']}",
                      "","월별 신규 저장량 · 새 형식"])
        lines.extend(f"{k}  {mb(v)}" for k,v in result["monthly_bytes"].items())
    lines.extend(["","추가 저장량 추정 · 최근 28일의 신규 저장량이 유지되는 경우"])
    if result["forecast"]:
        lines.extend(f"{k}년  {mb(v)}" for k,v in result["forecast"].items())
    else:
        lines.append("직전 28일 모두 새 형식 기록이 쌓인 뒤 계산합니다.")
    lines.extend(["","Drive의 다른 파일, 휴지통, 파일 버전, 집필 자료와 PDF는 제외합니다.",
                  "미완료 업로드도 합계에 포함하며 파일을 자동 삭제하지 않습니다."])
    dest=root/"Reports"
    dest.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        f=Path(tmp)/"storage.txt"
        f.write_text("\n".join(lines)+"\n",encoding="utf-8-sig")
        os.replace(f,dest/f.name)


if __name__=="__main__":
    import argparse
    import backup
    parser=argparse.ArgumentParser()
    parser.add_argument("destination",type=Path)
    args=parser.parse_args()
    os.environ["RCLONE_CONFIG"]=str(backup.ROOT/".private"/"economy.conf")
    report(args.destination.resolve(),backup.REMOTE)
