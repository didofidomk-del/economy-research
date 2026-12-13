"""Official monthly changes from NBS China and Taiwan DGBAS releases."""
import html
import os
import re
import subprocess
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from urllib.parse import urljoin

from macro import shift

CN = "https://www.stats.gov.cn/english/PressRelease/"
TW = "https://eng.stat.gov.tw/News.aspx?n=2317"
LABELS = {"CN_CPI": "중국 소비자물가", "CN_PPI": "중국 공업제품 생산자물가",
          "TW_CPI": "대만 소비자물가", "TW_PPI": "대만 생산자물가"}
MONTHS = "January February March April May June July August September October November December".split()
TITLE = {"Consumer Price Index in": "CN_CPI", "Industrial Producer Price Indexes in": "CN_PPI",
         "The Price Indices for": "TW"}
MOVE = r"(increased|rose|decreased|fell|declined|dropped|went up|went down) (?:by )?(\d+(?:\.\d+)?)\s*%"


def fetch(url):
    # Use the system CA store on Windows. No redirects, credentials or insecure TLS.
    result = subprocess.run(["curl.exe" if os.name == "nt" else "curl",
                             "-q", "-fsS", "--proto", "=https", "--retry", "2",
                             "--max-time", "18", "--max-filesize", "3000000", url],
                            capture_output=True, timeout=65)
    if result.returncode:
        raise RuntimeError("Public release unavailable")
    return result.stdout.decode("utf-8-sig")


class Index(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.links = {}

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        a = dict(attrs)
        title = " ".join((a.get("title") or "").split())
        url = urljoin(self.base, a.get("href") or "")
        for prefix, code in TITLE.items():
            m = re.fullmatch(prefix + r" ([A-Za-z]+) (20\d\d)", title)
            if not m or m[1] not in MONTHS:
                continue
            if code == "TW":
                if self.base != TW or not re.fullmatch(r"https://eng\.stat\.gov\.tw/News_Content\.aspx\?n=2317&s=\d+", url):
                    continue
            elif self.base != CN or not re.fullmatch(re.escape(CN) + r"\d{6}/t\d{8}_\d+\.html", url):
                continue
            day = date(int(m[2]), MONTHS.index(m[1])+1, 1)
            self.links.setdefault(code, {})[day] = url


def parse(body, code, day):
    text = " ".join(html.unescape(re.sub(r"<[^>]*>", " ", body)).split())
    period = f"{MONTHS[day.month-1]} {day.year}"
    if code.startswith("TW"):
        # Decimal points also occur within the PPI sentence.
        match = re.search(r"The CPI in " + period + r" (.{1,180}?)\. The PPI (.{1,180}?)\.(?= |$)", text, re.I)
        if not match:
            raise ValueError("Unexpected DGBAS release")
        clause = match[1 if code == "TW_CPI" else 2]
        pattern = MOVE + rf" compared with the same month of {day.year-1}$"
    else:
        label = r"Consumer Price Index \(CPI\)" if code == "CN_CPI" else r"producer price index for industrial products \(PPI\)"
        clause = text
        pattern = rf"In {period}, China[’']s {label} " + MOVE + r" year on year"
    m = re.search(pattern, clause, re.I)
    if not m:
        raise ValueError("Missing year-on-year figure")
    return float(m[2]) * (1 if m[1].lower() in ("increased", "rose", "went up") else -1)


def releases(get):
    cn, tw = Index(CN), Index(TW)
    for page in range(4):
        cn.feed(get(CN if not page else CN + f"index_{page}.html"))
        if all(len(cn.links.get(k, {})) >= 3 for k in ("CN_CPI","CN_PPI")):
            break
    tw.feed(get(TW))
    cache = {}
    for code in LABELS:
        links = tw.links.get("TW", {}) if code.startswith("TW") else cn.links.get(code, {})
        if len(links) < 2:
            raise ValueError("Insufficient official releases")
        for day in sorted(links, reverse=True)[:3]:
            url = links[day]
            if url not in cache:
                cache[url] = get(url)
            yield code, day, parse(cache[url], code, day), url


def history(db, code):
    return {date.fromisoformat(day): (rev, value, url) for day, rev, value, url in db.execute(
        "SELECT start,revision,value,source FROM asia WHERE series=? ORDER BY start,revision", (code,))}


def summary(db, today):
    data = {}
    for code, label in LABELS.items():
        values = history(db, code)
        day = max(values)
        _, value, source = values[day]
        prior = values.get(shift(day, -1))
        data[code] = dict(label=label, period=day.isoformat()[:7], yoy_pct=value, source=source,
                          change_pp=round(value-prior[1], 4) if prior else None,
                          stale=(today-shift(day, 1)).days+1 > 45)
    return data


def collect(db, today, get=fetch, full=False):
    db.execute("""CREATE TABLE IF NOT EXISTS asia(
        series TEXT, start TEXT, revision INTEGER, value REAL NOT NULL CHECK(value>=-100),
        unit TEXT, source TEXT, released_at TEXT, collected_at TEXT,
        PRIMARY KEY(series,start,revision))""")
    old = {name:history(db, name) for name in LABELS}
    seen = {}
    rows=list(releases(get))
    archived=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='price_backfills'").fetchone()
    for code, day, value, url in rows:
        if shift(day, 1) > today or not -100 <= value < float("inf"):
            raise ValueError("Invalid monthly release")
        seen[code] = max(day, seen.get(code, day))
        if full or archived:
            continue
        rev, previous, source = old[code].get(day, (0, None, None))
        if (value, url) != (previous, source):
            db.execute("INSERT INTO asia VALUES(?,?,?,?,?,?,NULL,?)",
                       (code, str(day), rev+1, value, "YoY %", url, datetime.now(UTC).isoformat()))
    for code in LABELS:
        if old[code] and max(old[code]) > seen[code]:
            raise ValueError("Release list regressed")
    if full or archived:
        import prices
        prices.apply(db,old,rows,full)
    return summary(db, today)
