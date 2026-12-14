"""Separate, versioned international time series archive."""
import csv
import hashlib
import io
import itertools
import json
import math
import os
import re
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import columns
import provider_catalog
from snapshot import rclone
from sources import xml

# Empty URL dimensions are expanded locally to validate the response.
TABLES = {
    'WEO': ('IMF', 'IMF.RES,WEO,9.0.0', 'COUNTRY INDICATOR FREQUENCY',
            'KOR+USA+JPN.NGDP_RPCH+PCPIPCH+LUR+BCA_NGDPD+GGXWDG_NGDP.A', '%'),
    'CPI': ('IMF', 'IMF.STA,CPI,5.0.0',
            'COUNTRY INDEX_TYPE COICOP_1999 TYPE_OF_TRANSFORMATION FREQUENCY',
            'KOR+USA+JPN.CPI._T.YOY_PCH_PA_PT.M', '% YoY'),
    'CLI': ('OECD', 'OECD.SDD.STES,DSD_STES@DF_CLI,4.1',
            'REF_AREA FREQ MEASURE UNIT_MEASURE ACTIVITY ADJUSTMENT TRANSFORMATION TIME_HORIZ METHODOLOGY',
            'KOR+USA+JPN.M.LI+BCICP+CCICP.IX._Z.AA.IX._Z.H', 'index'),
    'DSR': ('BIS', 'BIS,WS_DSR,1.0', 'FREQ BORROWERS_CTY DSR_BORROWERS', 'Q.KR+US+JP.', '%'),
    'EER': ('BIS', 'BIS,WS_EER,1.0', 'FREQ EER_TYPE EER_BASKET REF_AREA', 'M..B.KR+US+JP', 'index'),
    'TC': ('BIS', 'BIS,WS_TC,2.0',
           'FREQ BORROWERS_CTY TC_BORROWERS TC_LENDERS VALUATION UNIT_TYPE TC_ADJUST',
           'Q.KR+US+JP..A.M.770.A', '% GDP'),
}
WILDCARDS = {'DSR': 'N+P+H', 'EER': 'N+R', 'TC': 'G+N+H+P+C'}
BANK = {'FM01': 'STRDCLUCON,STRDCLUCONH,STRDCLUCONL,STRDCLUCV',
        'FM08': ','.join(['FXERD%02d' % n for n in (1,2,3,4,5,6,7,31,32,33,34,35,36,39)]
                         + ['FXERM%02d' % n for n in (3,5,6,7,8,9,11,15)]),
        'MD02': 'MAM1YAM2M2MO,MAM1YAM3M3MO'}
REMOTE = 'economy:international'
FIELDS = 'series period amount classification unit actual_through'.split()


def check(condition):
    if not condition:
        raise ValueError('Unexpected series data')


def url(k, monthly=False):
    if k in BANK:
        codes = BANK[k]
        if k == 'FM08':
            codes = ','.join(c for c in codes.split(',') if c.startswith('FXERM') == monthly)
        return ('https://www.stat-search.boj.or.jp/api/v1/getDataCode?format=json&lang=en&db='
                + k + '&code=' + codes)
    org, flow, _, key, _ = TABLES[k]
    return provider_catalog.FLOW[org].split('dataflow/')[0] + 'data/' + flow + '/' + key


class CallLimit(RuntimeError):
    pass


class BankBudget:
    def __init__(self, limit):
        self.remaining = limit

    def get(self, address):
        if self.remaining <= 0:
            raise CallLimit('BOJ run budget exhausted')
        self.remaining -= 1
        time.sleep(4)
        return provider_catalog.download(address)


def bank_pages(k, start, budget=None):
    budget = budget or BankBudget(16)
    codes = BANK[k].split(',')
    if k == 'FM08':
        groups = [[c for c in codes if c.startswith(prefix)] for prefix in ('FXERD','FXERM')]
    else:
        groups = [codes]
    items = []
    for group in groups:
        if group:
            items.extend(bank_group(k, start, group, budget))
    return json.dumps(dict(STATUS=200, PARAMETER=dict(DB=k), NEXTPOSITION=None, RESULTSET=items)).encode()


def bank_group(k, start, codes, budget):
    base = url(k).split('&code=')[0] + '&code=' + ','.join(codes)
    base += '&startDate=' + start + '01' if start else ''
    items = []
    position = 1
    limit = len(codes)
    while position <= limit:
        page = json.loads(budget.get(base + '&startPosition=' + str(position)))
        check(str(page['STATUS']) == '200' and page['PARAMETER']['DB'] == k)
        check(int(page['PARAMETER']['STARTPOSITION']) == position and page['RESULTSET'])
        items.extend(page['RESULTSET'])
        if page['NEXTPOSITION'] is None:
            check(len(items) == limit and {item['SERIES_CODE'] for item in items} == set(codes))
            return items
        position = int(page['NEXTPOSITION'])
        check(position == len(items) + 1)
    raise ValueError('Invalid continuation')


def fetch(k, start=None):
    if k in BANK:
        return bank_pages(k, start)
    return subprocess.run(['curl.exe' if os.name == 'nt' else 'curl', '-q', '-fsSL',
        '--compressed', '--proto', '=https', '--proto-redir', '=https', '--max-time', '60',
        '--max-filesize', '30000000', '--retry', '1', '-H', 'Accept: text/csv',
        url(k) + ('?startPeriod=' + start if start else '')],
        check=True, capture_output=True, timeout=130).stdout


def bank_rows(k, body):
    data = json.loads(body)
    check(str(data['STATUS']) == '200' and data['PARAMETER']['DB'] == k
          and data['NEXTPOSITION'] is None)
    for item in data['RESULTSET']:
        code = item['SERIES_CODE']
        monthly = k == 'MD02' or code.startswith('FXERM')
        unit = {'MD02': '%', 'FM08': 'Yen per U.S. Dollar',
                'FM01': '100 million yen' if code == 'STRDCLUCV' else 'percent per annum'}[k]
        if code in ('FXERD06','FXERD07','FXERD35','FXERD36','FXERM11','FXERM15'):
            unit = 'Million U.S. Dollars'
        elif code == 'FXERD39':
            unit = 'Jan.4.1999=100'
        elif code.startswith('FXERD3'):
            unit = 'U.S. Dollar per Euro'
        check(item['UNIT'] == unit and item['FREQUENCY'] == ('MONTHLY' if monthly else 'DAILY'))
        v = item['VALUES']
        for date, value in zip(v['SURVEY_DATES'], v['VALUES'], strict=True):
            period = datetime.strptime(str(date), '%Y%m' if monthly else '%Y%m%d')
            yield code, period.strftime('%Y-%m' if monthly else '%Y-%m-%d'), value, 'observed', unit, None


def records(k, body):
    org, flow, *_ = TABLES[k]
    if org == 'BIS':
        for s in xml(body).findall('.//{*}Series'):
            if k == 'TC':
                check(s.get('UNIT_MULT') == '0' and s.get('UNIT_MEASURE') == '367')
            for obs in s.findall('{*}Obs'):
                check(obs.get('OBS_CONF') == 'F' and obs.get('OBS_STATUS') == 'A')
                yield s.attrib | obs.attrib
    else:
        agency, name, version = flow.split(',')
        csv.field_size_limit(4000000)
        for row in csv.DictReader(io.StringIO(body.decode('utf-8-sig'))):
            check(row['DATAFLOW'] == f'{agency}:{name}({version})')
            check(row['SCALE'] == '0' if org == 'IMF' else
                  row['UNIT_MULT'] == '0' and row['OBS_STATUS'] == 'A')
            yield row


def sdmx_rows(k, body):
    _, _, dims, _, unit = TABLES[k]
    for row in records(k, body):
        code = '.'.join(row[d] for d in dims.split())
        period = row['TIME_PERIOD'].replace('-M', '-').replace('-Q', 'Q')
        cutoff = None
        kind = 'observed'
        if k == 'WEO':
            cutoff = row['LATEST_ACTUAL_ANNUAL_DATA']
            check(all(re.fullmatch(r'\d{4}', x) for x in (period, cutoff)))
            if period > cutoff:
                kind = 'estimate_or_forecast'
        elif k in ('DSR', 'TC'):
            check(re.fullmatch(r'\d{4}Q[1-4]', period))
        else:
            check(re.fullmatch(r'\d{4}-(0[1-9]|1[012])', period))
        yield code, period, row['OBS_VALUE'], kind, unit, cutoff


def parse(k, body):
    if k in BANK:
        expected = set(BANK[k].split(','))
        source = bank_rows(k, body)
    else:
        choices = [(d or WILDCARDS[k]).split('+') for d in TABLES[k][3].split('.')]
        expected = {'.'.join(t) for t in itertools.product(*choices)}
        source = sdmx_rows(k, body)
    rows = []
    seen = set()
    for code, period, value, kind, unit, cutoff in source:
        check(code in expected and (code, period) not in seen)
        seen.add((code, period))
        if value is None:
            kind = 'missing'
        else:
            value = float(value)
            check(math.isfinite(value))
        rows.append((code, period, value, kind, unit, cutoff))
    check({r[0] for r in rows if r[2] is not None} == expected)
    return sorted(rows)


def encode(db, folder, rows):
    src = folder / 'rows.csv'
    target = folder / 'rows.parquet'
    with src.open('w', newline='', encoding='utf8') as f:
        writer = csv.writer(f)
        writer.writerow(FIELDS)
        writer.writerows(rows)
    db.execute("""COPY (SELECT series, period, amount::DOUBLE AS amount, classification,
                 unit, actual_through FROM read_csv(?, header=true, all_varchar=true)
                 ORDER BY series, period) TO ? (FORMAT PARQUET, COMPRESSION ZSTD)""",
               [str(src), str(target)])
    check(db.execute('SELECT * FROM read_parquet(?) ORDER BY series, period',
                     [str(target)]).fetchall() == rows)
    return target.read_bytes()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def publish(folder, name, data, names):
    path = folder / name
    remote = REMOTE + '/' + name
    if name not in names:
        path.write_bytes(data)
        rclone('copyto', str(path), remote, '--immutable')
    rclone('copyto', remote, str(folder / 'verify'), '--ignore-times')
    check((folder / 'verify').read_bytes() == data)


def filenames(k, part):
    names = [part['file']] if 'file' in part else part['files']
    allowed = {url(k)}
    if k == 'FM08':
        allowed.add(url(k).split('&code=')[0] + '&code=FXERD01,FXERD04')
    check(names and len(names) == len(set(names)) and part['source'] in allowed)
    for name in names:
        check(re.fullmatch(k + r'-(?:\d{4}-)?[a-f0-9]{64}\.parquet', name))
    return names


def restore(db, folder, version):
    check(re.fullmatch(r'\d{20}-[a-f0-9]{64}\.json', version))
    raw = rclone('cat', REMOTE + '/' + version).encode()
    check(digest(raw) == version[21:-5])
    parts = json.loads(raw)
    check(set(parts) == set(TABLES) | set(BANK))
    folder.mkdir()
    args = []
    for k, part in parts.items():
        for name in filenames(k, part):
            args.extend(['--include', name])
    rclone('copy', REMOTE, str(folder), *args)
    result = {}
    for k, part in parts.items():
        rows = []
        for name in filenames(k, part):
            path = folder / name
            check(digest(path.read_bytes()) == name[-72:-8])
            rows.extend(db.execute('SELECT * FROM read_parquet(?)', [str(path)]).fetchall())
        check(len(rows) == len({r[:2] for r in rows}))
        result[k] = sorted(rows)
    return parts, result


def changes(before, after):
    previous = {r[:2]: r[2:] for r in before}
    for row in after:
        old = previous.pop(row[:2], None)
        if old is None:
            kind = 'new'
        elif old[2] != row[4]:
            raise ValueError('Unit changed')
        elif old[1] != row[3]:
            kind = 'status'
        elif old[0] != row[2]:
            kind = 'revision'
        else:
            continue
        yield (kind, *row[:2], old[0] if old else None, row[2],
               old[1] if old else None, row[3], row[4])
    check(not previous)


def partition(rows):
    groups = {}
    for row in rows:
        year = int(row[1][:4])
        key = '0000' if year < 2025 else str(year // 5 * 5)
        groups.setdefault(key, []).append(row)
    return groups


def merge(before, recent, start):
    if start:
        check(all(r[1][:4] >= start for r in recent))
        recent = sorted([r for r in before if r[1][:4] < start] + recent)
    for _ in changes(before, recent):
        pass
    return recent


def update(k, before, loader, start):
    if start:
        try:
            recent = parse(k, loader(k, start))
            if k == 'WEO':
                # A new vintage can move the actual/estimate boundary before the window.
                check({(r[0], r[5]) for r in before} == {(r[0], r[5]) for r in recent})
            return merge(before, recent, start)
        except (ValueError, KeyError, csv.Error):
            print('Rechecking complete history', k, flush=True)
    return merge(before, parse(k, loader(k, None)), None)


def run(loader=None):
    if loader is None:
        budget = BankBudget(16)

        def loader(k, start):
            return bank_pages(k, start, budget) if k in BANK else fetch(k, start)

    with tempfile.TemporaryDirectory() as tmp, columns.connect() as db:
        folder = Path(tmp)
        rclone('mkdir', REMOTE)
        names = set(rclone('lsf', REMOTE, '--files-only').splitlines())
        versions = sorted(n for n in names if re.fullmatch(r'\d{20}-[a-f0-9]{64}\.json', n))
        previous, prior = restore(db, folder / 'baseline', versions[-1]) if versions else ({}, {})
        now = datetime.now(UTC)
        week = now.strftime('%G-%V')
        parts, files = {}, {}
        for k in (*TABLES, *BANK):
            print('Checking', k, flush=True)
            old = previous.get(k, {})
            start = str(now.year - 1) if old.get('full_week') == week and old['source'] == url(k) else None
            rows = update(k, prior.get(k, []), loader, start)
            blocks = []
            for period, group in sorted(partition(rows).items()):
                data = encode(db, folder, group)
                name = k + '-' + period + '-' + digest(data) + '.parquet'
                files[name] = data
                blocks.append(name)
            part = dict(files=blocks, source=url(k), provider='BOJ' if k in BANK else TABLES[k][0],
                        collected=datetime.now(UTC).isoformat(), released=None)
            part['full_week'] = week
            if k == 'FM08' and 'FXERM' in BANK[k]:
                part['monthly_source'] = url(k, True)
            parts[k] = part
        for name, data in files.items():
            if name not in names or not (folder / 'baseline' / name).exists():
                publish(folder, name, data, names)
        if versions and all(previous[k].get('files') == p['files'] and
                            previous[k].get('full_week') == p.get('full_week') for k, p in parts.items()):
            print('Verified unchanged archive')
            return
        raw = json.dumps(parts, sort_keys=True).encode()
        name = datetime.now(UTC).strftime('%Y%m%d%H%M%S%f') + '-' + digest(raw) + '.json'
        publish(folder, name, raw, names)
        print('Verified new archive')


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        raise SystemExit('Archive stopped: ' + type(exc).__name__) from None
