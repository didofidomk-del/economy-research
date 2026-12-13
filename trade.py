"""Korean monthly trade releases. Units are USD 100 million unless noted."""
import html
import re
from datetime import date
from urllib.parse import quote

ROOT = "https://www.motir.go.kr/kor/article/ATCL3f49a5a8c"
INDEX = ROOT + "?searchKeyword=" + quote("수출입 동향")
GROUPS = [
    "반도체 디스플레이 무선통신기기 컴퓨터 자동차 자동차부품 선박",
    "석유제품 석유화학 이차전지 일반기계 전기기기 철강 비철금속",
    "농수산식품 화장품 생활용품 섬유 가전 바이오헬스",
]
NUM = r"([0-9][0-9,]*(?:\.\d+)?)"


def compact(body):
    return "".join(html.unescape(re.sub("<[^>]*>", "", body)).split())


def links(body):
    result = {}
    for ref, title in re.findall(r'href="/kor/article/ATCL3f49a5a8c/(\d+)/view[^>]*>(.*?)</a>', body, re.S):
        m = re.fullmatch(r"(20\d\d)년(\d{1,2})월수출입동향", compact(title))
        if m:
            result.setdefault(date(int(m[1]), int(m[2]), 1), f"{ROOT}/{ref}/view?pageIndex=1")
    if not result:
        raise ValueError("No ministry trade releases")
    return sorted(result.items(), reverse=True)[:3]


def amount(s):
    return float(s.replace(",", ""))


def parse(body, month):
    text = compact(body)
    if f"{month.year}년{month.month}월수출입동향" not in text:
        raise ValueError("Trade period mismatch")
    stamp = date.fromisoformat(re.search(r"등록일(\d{4}-\d\d-\d\d)", text)[1])
    if not 25 <= (stamp-month).days <= 65:
        raise ValueError("Release date mismatch")
    scope = re.search(r"총괄.{0,24}?월수출은(.{1,210}?)를?기록", text)
    if not scope:
        raise ValueError("No monthly totals")
    clause = scope[1]
    def flow(text):
        m = re.search(NUM + r"%(증가|감소)한" + NUM + r"억(?:달러|불)", text)
        if not m:
            raise ValueError("Missing monthly flow")
        return amount(m[3]), amount(m[1]) * (1 if m[2]=="증가" else -1)
    a, b = clause.split("수입은", 1)
    exports, ex_yoy = flow(a)
    imports, im_yoy = flow(b)
    m = re.search(r"무역수지는" + NUM + r"억(?:달러|불)(흑자|적자)", b)
    if not m:
        raise ValueError("Missing balance")
    balance = amount(m[1]) * (1 if m[2]=="흑자" else -1)
    if min(exports, imports) <= 0 or abs(exports-imports-balance) > 0.151:
        raise ValueError("Inconsistent trade balance")
    values = {"exports":("수출",exports,ex_yoy), "imports":("수입",imports,im_yoy),
              "balance":("무역수지",balance,None)}
    for group in GROUPS:
        products = group.split()
        start = group.replace(" ", "") + ("총수출액" if group == GROUPS[-1] else "")
        if start not in text:
            raise ValueError("Unexpected product headings")
        rest = text.split(start, 1)[1]
        for name in products:
            hit = re.match(NUM + r"\(([+△▲−-]?)(\d+(?:\.\d+)?)%?\)", rest)
            if not hit:
                raise ValueError("Incomplete product table")
            value = amount(hit[1])
            if value > exports + 0.5:
                raise ValueError("Product exceeds exports")
            yoy = float(hit[3]) * (-1 if hit[2] in ("△","▲","−","-") else 1)
            values[name] = (name+" 수출",value,yoy)
            rest = rest[hit.end():]
    detail = re.search(r"반도체수출\(" + NUM + r"억달러,([+△-])" + NUM + r"%?\)",text)
    if detail:
        if abs(amount(detail[1])-values["반도체"][1]) > 0.51:
            raise ValueError("Semiconductor mismatch")
        values["반도체"] = ("반도체 수출", amount(detail[1]), amount(detail[3])*(1 if detail[2]=="+" else -1))
    return stamp.isoformat(), values
