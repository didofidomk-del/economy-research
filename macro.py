"""Monthly and quarterly observations, keyed by reference period, not release date."""
import csv
import io
import json
import math
from datetime import UTC, date, datetime
from typing import NamedTuple
from urllib.parse import quote

ECOS = "https://ecos.bok.or.kr/api/StatisticSearch"


class Series(NamedTuple):
    label: str
    unit: str
    metric: str
    adjusted: bool

    @property
    def step(self):
        return 3 if self.metric == "qoq_pct" else 1


SERIES = {
    "901Y009/0": Series("한국 소비자물가", "2020=100", "yoy_pct", False),
    "CPIAUCNS": Series("미국 소비자물가", "1982-84=100", "yoy_pct", False),
    "901Y027/I61BC/I28B": Series("한국 실업률", "%", "mom_pp", True),
    "UNRATE": Series("미국 실업률", "%", "mom_pp", True),
    "200Y104/1400": Series("한국 실질 GDP", "십억원", "qoq_pct", True),
    "GDPC1": Series("미국 실질 GDP", "2017년 연쇄가격 십억 달러(연율)", "qoq_pct", True),
    "PAYEMS": Series("미국 비농업 고용", "천 명", "mom_thousands", True),
}


def source(code):
    return ECOS if "/" in code else "https://fred.stlouisfed.org/graph/fredgraph.csv?id=" + code


def shift(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, 1)


def period(day, step):
    return f"{day.year}Q{day.month//3+1}" if step == 3 else day.strftime("%Y-%m")


def observations(code, spec, today, key, sample, get):
    if "/" not in code:
        for row in csv.DictReader(io.StringIO(get(source(code)))):
            yield date.fromisoformat(row.get("observation_date") or row["DATE"]), row[code]
        return
    table, items = code.split("/", 1)
    step = spec.step
    cycle = "Q" if step == 3 else "M"
    end = date(today.year, today.month - (today.month-1) % step, 1)
    # Public sample responses are limited to ten rows. Include last year's CPI base.
    windows = [(0, 9), (10, 19)] if sample and spec.metric == "yoy_pct" else [(0, 9 if sample else 119)]
    for near, far in windows:
        first, last = shift(end, -far*step), shift(end, -near*step)
        bounds = "/".join(period(d, step).replace("-", "") for d in (first, last))
        url = f"{ECOS}/{quote(key, safe='')}/json/kr/1/{far-near+1}/{table}/{cycle}/{bounds}/{items}"
        data = json.loads(get(url))["StatisticSearch"]
        if len(data["row"]) != int(data["list_total_count"]):
            raise ValueError("Incomplete ECOS response")
        for row in data["row"]:
            actual = "/".join(filter(None, [row["STAT_CODE"]] + [row.get(f"ITEM_CODE{i}") for i in range(1, 5)]))
            if actual != code or row["UNIT_NAME"] != spec.unit:
                raise ValueError("Unexpected ECOS series")
            raw = row["TIME"]
            day = date(int(raw[:4]), int(raw[4:]) if step == 1 else 3*int(raw[-1])-2, 1)
            if not first <= day <= last or raw != period(day, step).replace("-", ""):
                raise ValueError("Unexpected ECOS period")
            yield day, row["DATA_VALUE"]


def summarize(values, spec, today):
    current = max(values)
    base = shift(current, -12 if spec.metric == "yoy_pct" else -spec.step)
    value, previous = values[current], values.get(base)
    delta = None
    if previous is not None:
        delta = (value/previous-1)*100 if spec.metric.endswith("_pct") else value-previous
        delta = round(delta, 6)
    age = (today-shift(current, spec.step)).days + 1
    return dict(label=spec.label, unit=spec.unit, seasonally_adjusted=spec.adjusted,
                period=period(current, spec.step), value=value, base_period=period(base, spec.step),
                base_value=previous, metric=spec.metric, change=delta,
                stale=age > (100 if spec.step == 3 else 45))


def history(db, code):
    return {date.fromisoformat(d): (rev, value) for d, rev, value in db.execute(
        "SELECT start,revision,value FROM macro WHERE series=? ORDER BY start,revision", (code,))}


def collect(db, today, key, sample, get):
    db.execute("""CREATE TABLE IF NOT EXISTS macro(
        series TEXT, start TEXT, revision INTEGER, value REAL NOT NULL,
        source TEXT, unit TEXT, released_at TEXT, collected_at TEXT,
        PRIMARY KEY(series,start,revision))""")
    for code, spec in SERIES.items():
        old = history(db, code)
        values = {}
        for day, raw in observations(code, spec, today, key, sample, get):
            if day.day != 1 or (day.month-1) % spec.step or day in values or shift(day, spec.step) > today:
                raise ValueError("Invalid period")
            if raw in (None, "", "."):
                continue
            value = float(raw)
            if not math.isfinite(value) or not (0 <= value <= 100 if spec.unit == "%" else value > 0):
                raise ValueError("Invalid macro value")
            values[day] = value
        if len(values) < 2 or (old and max(values) < max(old)):
            raise ValueError("Insufficient or regressed series")
        stamp = datetime.now(UTC).isoformat()
        for day, value in values.items():
            revision, prior = old.get(day, (0, None))
            if value != prior:
                db.execute("INSERT INTO macro VALUES(?,?,?,?,?,?,NULL,?)",
                           (code, str(day), revision+1, value, source(code), spec.unit, stamp))
    return briefing(db, today)


def briefing(db, today):
    result = {}
    for code, spec in SERIES.items():
        values = {day: value for day, (_, value) in history(db, code).items()}
        result[code] = dict(source=source(code), **summarize(values, spec, today))
    return result
