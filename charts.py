"""Self-contained SVG chartbook. Only observed values are plotted."""
from datetime import date, timedelta
from html import escape
from math import ceil, floor, log10

import macro
import asia

COLORS = ("#007466", "#b44a27")
STYLE = """
*{box-sizing:border-box}body{margin:0;color:#142e3c;background:#f2f4f2;font:16px/1.7 'Malgun Gothic',sans-serif;word-break:keep-all}
main{max-width:1140px;margin:auto;padding:36px}header{border-top:6px solid #123649;padding:16px 0 22px}
.mast{display:flex;justify-content:space-between;gap:10px;font:bold 13px/1.6 Arial;letter-spacing:1.3px;color:#006858}
h1,h2,h3{line-height:1.32;letter-spacing:-.045em}h1{font-size:clamp(28px,4vw,46px);margin:28px 0 14px}
h2{font-size:24px;margin:22px 0 10px}h3{font-size:19px;margin:0 0 3px}
small,footer{color:#49616c;font-size:13px}a,summary{color:#006858}summary{cursor:pointer;font-size:13px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}
figure{margin:0;background:white;padding:20px;border-top:2px solid #98b3b3;break-inside:avoid}
svg{display:block;width:100%;font:13px Arial,sans-serif;color:#4c6272}
.legend{display:flex;gap:15px;flex-wrap:wrap;font-size:14px;margin-top:10px;font-weight:bold}
table{width:100%;font-size:13px;border-collapse:collapse;font-variant-numeric:tabular-nums}
td,th{text-align:right;padding:4px;border-bottom:1px solid #dae1e4}td:first-child,th:first-child{text-align:left}
footer{border-top:1px solid #99adad;margin-top:25px;padding:15px 0}p{margin:8px 0 14px}
@media(max-width:780px){main{padding:16px}.grid{grid-template-columns:1fr}figure{padding:14px}}
@page{size:A4;margin:14mm}
@media print{body{background:white;font-size:10pt}main{padding:0}.grid{grid-template-columns:1fr 1fr;gap:10px}figure{padding:8px}details{display:none}h1{font-size:24pt}h3{font-size:11pt}.legend,small,footer{font-size:8pt}}
"""


def macro_points(db, code):
    spec = macro.SERIES[code]
    values = {d: v for d, (_, v) in macro.history(db, code).items()}
    if spec.metric == "mom_pp":
        return values
    offset = 12 if spec.metric == "yoy_pct" else spec.step
    points = {}
    for day, val in values.items():
        prev = values.get(macro.shift(day, -offset))
        if prev is not None:
            points[day] = val-prev if code == "PAYEMS" else (val/prev-1)*100
    return points


def daily(db, table, code):
    sql = f"SELECT day,value FROM {table} WHERE series=? ORDER BY day,revision"
    return {date.fromisoformat(day): val for day, val in db.execute(sql, (code,))}


def panel(title, unit, lines, step=1, bars=False, months=12):
    dates = sorted(set().union(*(points.keys() for _, points in lines)))
    if not dates:
        return f"<figure><h3>{title}</h3>비교 관측 부족</figure>"
    end = dates[-1]
    if step:
        count = 8 if step == 3 else months
        dates = [macro.shift(end, i*step) for i in range(1-count, 1)]
        labels = [macro.period(d, step) for d in dates]
    else:
        dates = [d for d in dates if d >= end-timedelta(days=90)]
        labels = [str(d) for d in dates]
    values = [p[d] for _, p in lines for d in dates if d in p]
    if bars:
        values.append(0)
    lo, hi = min(values), max(values)
    raw = (hi-lo or max(abs(hi)*0.04, 0.4))/4
    scale = 10**floor(log10(raw))
    tick = next(n for n in (1, 2, 2.5, 5, 10) if n >= raw/scale)*scale
    low, high = floor(lo/tick), ceil(hi/tick)
    if high == low:
        high += 1
        low -= 1
    y = lambda v: 18+154*(high-v/tick)/(high-low)
    x = lambda d: 64+369*(d-dates[0]).days/max(1,(end-dates[0]).days)
    svg = [f'<svg viewBox="0 0 466 210" role="img" aria-label="{title}"><title>{title}</title>']
    for n in range(low,high+1):
        pos = y(n*tick)
        color = "#8ba1a3" if n==0 else "#dce5e6"
        svg.append(f'<path d="M52 {pos:.2f}H450" stroke="{color}"/>'
                   f'<text x="47" y="{pos+4:.2f}" fill="currentColor" text-anchor="end">{n*tick:g}</text>')
    for i in sorted({round((len(dates)-1)*j/3) for j in range(4)}):
        label = labels[i][2:] if step else labels[i][5:]
        svg.append(f'<text x="{x(dates[i]):.2f}" y="197" fill="currentColor" text-anchor="middle">{label}</text>')
    legend = []
    for (name, points), color in zip(lines, COLORS):
        visible = [d for d in dates if d in points]
        if not visible:
            continue
        last = visible[-1]
        legend.append(f'<span style="color:{color}">● {name} {points[last]:,.2f} · {labels[dates.index(last)]}</span>')
        previous = None
        for d in dates:
            if d not in points:
                previous = None
                continue
            px, py = x(d), y(points[d])
            tip = f'<title>{name} {labels[dates.index(d)]} · {points[d]:,.2f}</title>'
            if bars:
                c = color if points[d] >= 0 else COLORS[1]
                svg.append(f'<rect x="{px-9:.2f}" y="{min(py,y(0)):.2f}" width="18" height="{abs(py-y(0)):.2f}" fill="{c}">{tip}</rect>')
            else:
                if previous is not None and (step or (d-previous).days <= 5):
                    svg.append(f'<path d="M{x(previous):.2f} {y(points[previous]):.2f}L{px:.2f} {py:.2f}" stroke="{color}" stroke-width="2.4"/>')
                radius = 3.6 if step or d==last else 1.6
                svg.append(f'<circle cx="{px:.2f}" cy="{py:.2f}" r="{radius}" fill="{color}">{tip}</circle>')
            previous = d
    svg.append("</svg>")
    heads = "".join(f"<th>{name}</th>" for name,_ in lines)
    rows = []
    for d, label in reversed(list(zip(dates,labels))):
        cells = "".join(f"<td>{p[d]:,.2f}</td>" if d in p else "<td>—</td>" for _,p in lines)
        rows.append(f"<tr><td>{label}</td>{cells}</tr>")
    return (f"<figure><h3>{title}</h3><small>{unit}</small><div class='legend'>{''.join(legend)}</div>"
            f"{''.join(svg)}<details><summary>기간별 수치 보기</summary><table><tr><th>기간</th>{heads}</tr>"
            f"{''.join(rows)}</table></details></figure>")


def panels(db):
    def pair(kr, us):
        return [("한국", macro_points(db, kr)), ("미국", macro_points(db, us))]
    return [
        panel("소비자물가 상승률", "원계열 · 전년 동월 대비 %", pair("901Y009/0", "CPIAUCNS")),
        panel("실질 GDP 성장률", "계절조정 · 전 분기 대비 %, 연율 환산 없음", pair("200Y104/1400", "GDPC1"), 3),
        panel("실업률", "계절조정 · %", pair("901Y027/I61BC/I28B", "UNRATE")),
        panel("미국 비농업 고용 증감", "계절조정 · 전월 대비 천 명", [("미국", macro_points(db,"PAYEMS"))], bars=True),
        panel("미국 국채 수익률", "최근 90일 · 연 %", [(n,daily(db,"indicators",k)) for n,k in [("2년","DGS2"),("10년","DGS10")]], 0),
        panel("원·달러 매매기준율", "최근 90일 · 미국 달러당 원", [("한국은행",daily(db,"rates","731Y001/0000001"))], 0),
    ]


def page(info, body, title):
    mode = "시험" if info["sample"] else "운영"
    codes = ["CPIAUCNS","GDPC1","UNRATE","PAYEMS","DGS2","DGS10"]
    links = " · ".join(f'<a href="https://fred.stlouisfed.org/series/{c}">{c}</a>' for c in codes)
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title><style>{STYLE}</style><main>
<header><div class="mast"><span>ECONOMY RESEARCH</span><span>{escape(info['as_of'])} KST · {mode}</span></div>
<h1>{escape(title)}</h1></header>{body}
<footer>자료 기준은 관측 기간입니다. 표의 —는 관측값 또는 비교 기준이 없음을 뜻합니다. 계산에는 반올림 전 수치를 사용했습니다.<br>
<a href="https://ecos.bok.or.kr/">한국은행 ECOS</a> · 901Y009/0 · 200Y104/1400 · 901Y027/I61BC/I28B · 731Y001/0000001<br>
미국 연방준비은행 FRED · {links}</footer></main></html>"""


def render(db, info):
    if "asia" in info:
        cards = panels(db)
        for region, country in [("CN", "중국"), ("TW", "대만")]:
            lines = []
            for suffix, name in [("CPI", "소비자"), ("PPI", "공업 생산자" if region == "CN" else "생산자")]:
                points = asia.history(db, region+"_"+suffix)
                lines.append((name, {d: v for d, (_,v,_) in points.items()}))
            first = min(d for _, points in lines for d in points)
            last = max(d for _, points in lines for d in points)
            months = min(12, (last.year-first.year)*12+last.month-first.month+1)
            cards.append(panel(country+" 물가상승률", "공식 발표 · 전년 동월 대비 %", lines, months=months))
        sources = " · ".join(f'<a href="{escape(row["source"])}">{escape(row["label"])}</a>'
                             for row in info["asia"].values())
        grid = '<div class="grid">' + "".join(cards) + "</div>"
        return page(info, grid+"<p><small>중국 국가통계국 · 대만 행정원 주계총처 | "+sources+"</small></p>",
                    "한국·미국·중국·대만 경제지표 차트북")
    grid = '<div class="grid">' + "".join(panels(db)) + "</div>"
    return page(info, grid, "한미 경제지표 차트북")
