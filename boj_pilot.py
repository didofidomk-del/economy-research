"""Resumable BOJ frequency sample. Independent of publication snapshots."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import UTC, datetime
import io
import json
import math
from pathlib import Path
import re
import tempfile
from urllib.parse import quote
import zipfile

import catalog_db
import columns
from international import BankBudget, CallLimit, check, digest, encode, rclone

REMOTE = 'economy:boj-pilot'
BASE = 'https://www.stat-search.boj.or.jp/api/v1/getDataCode?format=json&lang=en'
FREQUENCIES = {'DAILY': 0, 'WEEKLY(MONDAY)': 0, 'WEEKLY(THURSDAY)': 0, 'MONTHLY': 12,
               'QUARTERLY': 4, 'SEMIANNUAL': 2, 'SEMIANNUAL(SEP)': 2, 'ANNUAL': 1, 'ANNUAL(MAR)': 1}


def ordinal(freq, period):
    n = FREQUENCIES[freq]
    if not n:
        check(len(period) == 8)
        return datetime.strptime(period, '%Y%m%d').toordinal()
    check(period.isdigit() and len(period) == (4 if n == 1 else 6))
    index = int(period[4:] or '1')
    check(1 <= index <= n)
    return int(period[:4]) * n + index


def plan(db, path):
    groups = defaultdict(list)
    counts = Counter()
    for agency, code, unit, freq, first, last in db.execute(
            "SELECT agency,code,unit,freq,first_date,last_date FROM read_parquet(?) WHERE portal='BOJ'",
            [str(path)]).fetchall():
        if not first or not last:
            continue
        gap = ordinal(freq, last) - ordinal(freq, first)
        check(gap >= 0)
        counts[freq] += gap // (7 if freq.startswith('WEEKLY') else 1) + 1
        groups[freq, agency].append((code, unit))
    check(set(counts) == set(FREQUENCIES))
    for freq in sorted(counts):
        agency = max((a for f, a in groups if f == freq), key=lambda a: (len(groups[freq, a]), a))
        sample = sorted(groups[freq, agency], key=lambda r: digest(r[0].encode()))
        yield freq, agency, dict(sample[:4 if freq == 'DAILY' else 25]), counts[freq]


def request(agency, codes, position):
    return (BASE + '&db=' + quote(agency, safe='') + '&code='
            + ','.join(quote(c, safe='') for c in codes) + '&startPosition=' + str(position))


def collect(freq, agency, codes, budget):
    seen, rows = set(), []
    position = 1
    while position <= len(codes):
        page = json.loads(budget.get(request(agency, codes, position)))
        params = page['PARAMETER']
        check(str(page['STATUS']) == '200' and params['DB'] == agency
              and int(params['STARTPOSITION']) == position and page['RESULTSET'])
        for item in page['RESULTSET']:
            code = item['SERIES_CODE']
            check(code in codes and code not in seen and item['FREQUENCY'] == freq
                  and (item['UNIT'] or None) == (codes[code] or None))
            seen.add(code)
            values = item['VALUES']
            check(values['SURVEY_DATES'])
            prev = -1
            for date, value in zip(values['SURVEY_DATES'], values['VALUES'], strict=True):
                try:
                    current = ordinal(freq, str(date))
                except ValueError:
                    print('Period shape',freq,type(date).__name__,len(str(date)),
                          'digits',str(date).isdigit(),'zero',date in (0,'0'),
                          'missing',value is None,'length',len(values['SURVEY_DATES']),flush=True)
                    raise
                check(current > prev)
                prev = current
                if value is not None:
                    value = float(value)
                    check(math.isfinite(value))
                rows.append((code, str(date), value, 'missing' if value is None else 'observed', codes[code] or None, None))
        if page['NEXTPOSITION'] is None:
            check(seen == set(codes))
            return sorted(rows)
        position = int(page['NEXTPOSITION'])
        check(position == len(seen) + 1)
    raise ValueError('Invalid continuation')


def pack(db, folder, job, budget, stamp=None):
    freq, agency, codes, total = job
    rows = collect(freq, agency, codes, budget)
    return pack_rows(db, folder, job, rows, stamp)


def pack_rows(db, folder, job, rows, stamp=None):
    freq, agency, codes, total = job
    check({row[0] for row in rows} == set(codes))
    data = encode(db, folder, rows)
    meta = dict(freq=freq, agency=agency, codes=list(codes), source=request(agency, codes, 1),
                collected=stamp or datetime.now(UTC).isoformat(), released=None, sha256=digest(data),
                rows=len(rows), missing=sum(r[2] is None for r in rows), size=len(data), population=total)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as z:
        z.writestr('rows.parquet', data)
        z.writestr('meta.json', json.dumps(meta))
    return buffer.getvalue()


def checkpoint(folder, key, names, create):
    matches = [n for n in names if re.fullmatch(key + r'-[a-f0-9]{64}\.zip', n)]
    check(len(matches) <= 1)
    if matches:
        name = matches[0]
    else:
        raw = create()
        name = key + '-' + digest(raw) + '.zip'
        path = folder / name
        path.write_bytes(raw)
        rclone('copyto', str(path), REMOTE + '/' + name, '--immutable')
    dest = folder / 'restored' / name
    if not dest.exists():
        dest.parent.mkdir(exist_ok=True)
        rclone('copyto', REMOTE + '/' + name, str(dest), '--ignore-times')
    check(digest(dest.read_bytes()) == name[-68:-4])
    with zipfile.ZipFile(dest) as z:
        meta = json.loads(z.read('meta.json'))
        check(digest(z.read('rows.parquet')) == meta['sha256'])
        return meta


def run(limit, output=None):
    check(1 <= limit <= 16)
    budget = BankBudget(limit)
    with tempfile.TemporaryDirectory() as tmp, columns.connect() as db:
        folder = Path(tmp)
        name = max(n for n in rclone('lsf', catalog_db.REMOTE, '--files-only').splitlines()
                   if re.fullmatch(catalog_db.PATTERN, n))
        path = folder / 'catalog.parquet'
        rclone('copyto', catalog_db.REMOTE + '/' + name, str(path))
        check(digest(path.read_bytes()) == name[21:-8])
        rclone('mkdir', REMOTE)
        names = rclone('lsf', REMOTE, '--files-only').splitlines()
        jobs = [(digest(json.dumps([name, job]).encode()), job) for job in plan(db, path)]
        filters = [arg for key, _ in jobs for arg in ('--include', key + '-*.zip')]
        if names:
            rclone('copy', REMOTE, str(folder / 'restored'), *filters)
        results = []
        for key, job in jobs:
            try:
                meta = checkpoint(folder, key, names, lambda: pack(db, folder, job, budget))
            except CallLimit:
                print('Paused at BOJ call limit. Resume on next invocation.')
                return False
            check((meta['freq'], meta['agency'], meta['codes']) == (job[0], job[1], list(job[2])))
            results.append(meta)
        if output:
            with output.open('x', encoding='utf-8-sig', newline='') as f:
                writer = csv.writer(f)
                writer.writerow('주기 DB 계열수 표본행 결측행 압축바이트 예상기간수 단순환산바이트 수집UTC'.split())
                for m in results:
                    writer.writerow([m['freq'], m['agency'], len(m['codes']), m['rows'], m['missing'],
                                     m['size'], m['population'], round(m['size']*m['population']/m['rows']),
                                     m['collected']])
        print('Verified BOJ sample. API requests:', limit - budget.remaining)
        return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--limit', type=int, default=12)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        done = run(args.limit, args.output)
    except Exception as error:
        raise SystemExit('BOJ sample stopped: ' + type(error).__name__) from None
    if not done:
        raise SystemExit(2)
