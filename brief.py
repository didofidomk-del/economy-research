"""Render verified reference data without generating analysis."""
LABELS = {"DEXKOUS": "원·달러 뉴욕 정오", "731Y001/0000001": "원·달러 매매기준율"}
METRICS = {"yoy_pct": ("전년 동월 대비", "%"), "qoq_pct": ("전 분기 대비", "%"),
           "mom_pp": ("전월 대비", "%p"), "mom_thousands": ("전월 대비", "천 명")}


def render(info):
    lines = [f"경제지표 집필 자료 | {info['as_of']} KST | " + ("시험" if info["sample"] else "운영"),
             "표시 기간은 관측 기준이며 발표일은 미확인입니다.",
             "GDP 증가율은 두 나라 모두 전 분기 대비이며 연율로 환산하지 않았습니다.",
             "실업률의 최신 기준월이 다르면 같은 달의 격차로 해석하지 마세요."]
    daily = {**info["rates"], **info["indicators"]}
    stale = [LABELS.get(k) or v["label"] for k, v in {**daily, **info["macro"]}.items() if v["stale"]]
    if stale:
        lines.append("지연 주의 | " + ", ".join(stale))
    lines.extend(["", "월별·분기별 지표"])
    for code, item in info["macro"].items():
        basis, unit = METRICS[item["metric"]]
        change = "비교 자료 없음" if item["change"] is None else f"{item['change']:+,.2f}{unit}"
        adjustment = "계절조정" if item["seasonally_adjusted"] else "원계열"
        lines.append(f"{item['label']} ({adjustment}) | {item['period']} | {item['value']:,} {item['unit']} | "
                     f"{basis} {change} (기준 {item['base_period']}) | {code}")
    if "asia" in info:
        lines.extend(["", "중국 국가통계국 · 대만 행정원 주계총처 | 월별 공식 발표"])
        for code, row in info["asia"].items():
            delta = "전월 자료 없음" if row["change_pp"] is None else f"전월 대비 상승률 {row['change_pp']:+.2f}%p"
            warning = "지연 주의 | " if row["stale"] else ""
            lines.append(f"{warning}{row['label']} | {row['period']} | 전년 동월 대비 {row['yoy_pct']:+.2f}% | {delta} | {code}")
            lines.append(row["source"])
    lines.extend(["", "일별 지표"])
    for code, item in daily.items():
        delta = f"{item['change_bp']:+.2f}bp" if "change_bp" in item else f"{item['change_pct']:+.2f}%"
        lines.append(f"{LABELS.get(code) or item['label']} | {item['day']} | {item['value']:,} {item['unit']} | "
                     f"{item['previous_day']} 대비 {delta} | {code}")
    lines.extend(["", "출처", "한국은행 ECOS | https://ecos.bok.or.kr/ | 통계표 및 항목 코드는 각 행에 표시"])
    for code in {**daily, **info["macro"]}:
        if "/" not in code:
            lines.append(f"FRED | https://fred.stlouisfed.org/series/{code}")
    return "\n".join(lines) + "\n"
