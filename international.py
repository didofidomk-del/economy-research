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
        'FM08': 'FXERD01,FXERD04', 'MD02': 'MAM1YAM2M2MO,MAM1YAM3M3MO'}
REMOTE = 'economy:international'
FIELDS = 'series period amount classification unit actual_through'.split()


def check(condition):
    if not condition:
        raise ValueError('Unexpected series data')


def url(k):
    if k in BANK:
        return ('https://www.stat-search.boj.or.jp/api/v1/getDataCode?format=json&lang=en&db='
                + k + '&code=' + BANK[k])
    org, flow, _, key, _ = TABLES[k]
    return provider_catalog.FLOW[org].split('dataflow/')[0] + 'data/' + flow + '/' + key


def fetch(k):
    if k in BANK:
        time.sleep(4)
        return provider_catalog.download(url(k))
    return subprocess.run(['curl.exe' if os.name == 'nt' else 'curl', '-q', '-fsSL',
        '--compressed', '--proto', '=https', '--proto-redir', '=https', '--max-time', '60',
        '--max-filesize', '30000000', '--retry', '1', '-H', 'Accept: text/csv', url(k)],
        check=True, capture_output=True, timeout=130).stdout


def bank_rows(k, body):
    data = json.loads(body)
    check(str(data['STATUS']) == '200' and data['PARAMETER']['DB'] == k
          and data['NEXTPOSITION'] is None)
    monthly = k == 'MD02'
    for item in data['RESULTSET']:
        code = item['SERIES_CODE']
        unit = {'MD02': '%', 'FM08': 'Yen per U.S. Dollar',
                'FM01': '100 million yen' if code == 'STRDCLUCV' else 'percent per annum'}[k]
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


def run(loader=fetch):
    with tempfile.TemporaryDirectory() as tmp, columns.connect() as db:
        folder = Path(tmp)
        parts = {}
        files = {}
        for k in (*TABLES, *BANK):
            print('Checking', k, flush=True)
            rows = parse(k, loader(k))
            data = encode(db, folder, rows)
            name = k + '-' + digest(data) + '.parquet'
            files[name] = data
            parts[k] = dict(file=name, source=url(k), provider='BOJ' if k in BANK else TABLES[k][0],
                            collected=datetime.now(UTC).isoformat(), released=None)
        rclone('mkdir', REMOTE)
        names = set(rclone('lsf', REMOTE, '--files-only').splitlines())
        versions = sorted(n for n in names if re.fullmatch(r'\d{20}-[a-f0-9]{64}\.json', n))
        if versions:
            last = versions[-1]
            rclone('copyto', REMOTE + '/' + last, str(folder / 'last'))
            raw = (folder / 'last').read_bytes()
            check(digest(raw) == last[21:-5])
            previous = json.loads(raw)
            for k, part in parts.items():
                old = previous[k]
                if old['file'] != part['file']:
                    check(re.fullmatch(k + r'-[a-f0-9]{64}\.parquet', old['file']))
                    path = folder / 'old'
                    rclone('copyto', REMOTE + '/' + old['file'], str(path), '--ignore-times')
                    check(digest(path.read_bytes()) == old['file'][len(k)+1:-8])
                    prior = db.execute('SELECT series, period FROM read_parquet(?)', [str(path)]).fetchall()
                    check(set(prior).issubset({r[:2] for r in parse_cached(db, folder, files[part['file']])}))
        for name, data in files.items():
            publish(folder, name, data, names)
        if versions and all(previous[k]['file'] == p['file'] for k, p in parts.items()):
            print('Verified unchanged archive')
            return
        raw = json.dumps(parts, sort_keys=True).encode()
        name = datetime.now(UTC).strftime('%Y%m%d%H%M%S%f') + '-' + digest(raw) + '.json'
        publish(folder, name, raw, names)
        print('Verified new archive')


def parse_cached(db, folder, data):
    path = folder / 'current.parquet'
    path.write_bytes(data)
    return db.execute('SELECT series, period FROM read_parquet(?)', [str(path)]).fetchall()


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        raise SystemExit('Archive stopped: ' + type(exc).__name__) from None
