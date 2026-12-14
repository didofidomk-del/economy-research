"""Initial history for a pinned inventory of SDMX series, isolated from publishing."""
import argparse
from contextlib import ExitStack
from collections import defaultdict
import csv
from datetime import UTC, datetime
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET

import boj_queue as storage
import columns
import international as intl
from international import check, digest, rclone

ROOT = 'economy:sdmx-history'
EXTRA_ROOT = 'economy:sdmx-extension'
EXTRA = {
    'POLICY': ('BIS','BIS,WS_CBPOL,1.0','FREQ REF_AREA'),
    'GAP': ('BIS','BIS,WS_CREDIT_GAP,1.0','FREQ BORROWERS_CTY TC_BORROWERS TC_LENDERS CG_DTYPE'),
    'ER': ('IMF','IMF.STA,ER,4.0.1','COUNTRY INDICATOR TYPE_OF_TRANSFORMATION FREQUENCY'),
    'PPI': ('IMF','IMF.STA,PPI,3.0.0','COUNTRY INDICATOR TYPE_OF_TRANSFORMATION FREQUENCY'),
    'FINMARK': ('OECD','OECD.SDD.STES,DSD_STES@DF_FINMARK,4.0',intl.TABLES['CLI'][2]),
    'MONAGG': ('OECD','OECD.SDD.STES,DSD_STES@DF_MONAGG,4.0',intl.TABLES['CLI'][2]),
}
TABLES = intl.TABLES | EXTRA
HEADER = 'series period amount classification unit scale status reference actual_through derivation'.split()


def inventory(path, tables=intl.TABLES):
    result = {}
    with zipfile.ZipFile(path) as z:
        for k, (org, flow, dims, *_) in tables.items():
            with io.TextIOWrapper(z.open(k+'.csv'), encoding='utf-8-sig') as f:
                rows = csv.reader(f)
                next(rows)
                codes = set()
                for agency, table, code, order, *_ in rows:
                    check((agency, table, order) == (org, flow, dims))
                    check(len(code.split('.')) == len(dims.split()) and code not in codes
                          and re.fullmatch(r'[\w]+(?:\.[\w]+)+', code))
                    codes.add(code)
                check(codes)
                result[k] = sorted(codes)
    return result


def plan(keys):
    jobs = []
    def add(k, selector, codes):
        check(codes)
        jobs.append((k, selector, sorted(codes)))
    for k in ('DSR', 'TC', 'CLI'):
        add(k, '' if k == 'CLI' else 'all', keys[k])
    add('EER','M...', [c for c in keys['EER'] if c.startswith('M.')])
    groups = {}
    for k, size in [('EER', 5), ('WEO', 12), ('CPI', 2)]:
        countries = defaultdict(list)
        for c in keys[k]:
            if k != 'EER' or c.startswith('D.'):
                countries[c.split('.')[-1 if k == 'EER' else 0]].append(c)
        groups[k] = []
        if k in ('WEO','CPI'):
            first = ['KOR','USA','JPN'] if k == 'WEO' else ['KOR']
            add(k, '+'.join(first) + ('..A' if k == 'WEO' else '....'),
                [c for country in first for c in countries.pop(country)])
        areas = sorted(countries)
        for i in range(0,len(areas),size):
            chunk = areas[i:i+size]
            selection = '+'.join(chunk)
            selector = {'EER':'D...'+selection, 'WEO':selection+'..A', 'CPI':selection+'....'}[k]
            groups[k].append((selector, [c for country in chunk for c in countries[country]]))
    for i in range(max(map(len, groups.values()))):
        for k, group in groups.items():
            if i < len(group):
                add(k, *group[i])
    for k, expected in keys.items():
        check(sorted(c for t, _, codes in jobs if t == k for c in codes) == sorted(expected))
    return jobs


def extra_plan(keys):
    jobs = []
    def add(k, selector, values):
        check(values)
        jobs.append((k,selector,sorted(values)))
    add('POLICY','M.',[c for c in keys['POLICY'] if c.startswith('M.')])
    add('GAP','all',keys['GAP'])
    for k in ('ER','PPI'):
        add(k,'KOR+JPN+USA...',[c for c in keys[k] if c.split('.')[0] in ('KOR','JPN','USA')])
    for k in ('FINMARK','MONAGG'):
        add(k,'',keys[k])
    daily = sorted(c for c in keys['POLICY'] if c.startswith('D.'))
    for i in range(0,len(daily),8):
        part = daily[i:i+8]
        add('POLICY','D.'+'+'.join(c.split('.')[1] for c in part),part)
    for k in ('PPI','ER'):
        parts = defaultdict(list)
        for code in keys[k]:
            country = code.split('.')[0]
            if country not in ('KOR','JPN','USA'):
                parts[country].append(code)
        areas = sorted(parts)
        for i in range(0,len(areas),4):
            chunk = areas[i:i+4]
            add(k,'+'.join(chunk)+'...',[code for a in chunk for code in parts[a]])
    for k, expected in keys.items():
        check(sorted(c for t,_,codes in jobs if t==k for c in codes)==sorted(expected))
    return jobs


def address(k, selector):
    if k in EXTRA:
        org, flow, _ = EXTRA[k]
        return intl.provider_catalog.FLOW[org].split('dataflow/')[0]+'data/'+flow+'/'+selector
    return intl.url(k).rsplit('/',1)[0] + '/' + selector


def fetch(k, selector):
    accept = ('application/vnd.sdmx.structurespecificdata+xml;version=2.1'
              if TABLES[k][0]=='IMF' else 'text/csv')
    time.sleep(5)
    return subprocess.run(['curl.exe' if os.name=='nt' else 'curl', '-q','-fsSL','--compressed',
        '--proto','=https','--proto-redir','=https','--max-time','125','--max-filesize','120000000',
        '-H','Accept: '+accept,address(k,selector)],check=True,timeout=140,capture_output=True).stdout


def records(k, raw, empty=None, restricted=None):
    if TABLES[k][0] == 'OECD':
        _, flow, dims, *_ = TABLES[k]
        agency, name, version = flow.split(',')
        for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
            check(row['DATAFLOW'] == f'{agency}:{name}({version})')
            yield '.'.join(row[d] for d in dims.split()), row, row['UNIT_MEASURE'], row['UNIT_MULT'], ''
        return
    datasets = intl.xml(raw).findall('{*}DataSet')
    check(len(datasets) == 1)
    ds = datasets[0]
    dims = TABLES[k][2].split()
    units, actual = {}, {}
    for g in ds.findall('{*}Group'):
        if k == 'WEO':
            if g.get('UNIT'):
                units[g.get('INDICATOR')] = g.get('UNIT')
            if g.get('LATEST_ACTUAL_ANNUAL_DATA'):
                actual[g.get('COUNTRY'),g.get('INDICATOR')] = g.get('LATEST_ACTUAL_ANNUAL_DATA')
        if k == 'EER':
            units[tuple(g.get(d) for d in dims[1:])] = g.get('UNIT_MEASURE')
    for series in ds.findall('{*}Series'):
        code = '.'.join(series.attrib[d] for d in dims)
        cutoff = ''
        unit = series.get('UNIT_MEASURE',ds.get('UNIT_MEASURE',''))
        scale = series.get('UNIT_MULT',ds.get('UNIT_MULT',''))
        if TABLES[k][0]=='IMF':
            security = series.get('SECURITY_CLASSIFICATION',ds.get('SECURITY_CLASSIFICATION'))
            access = series.get('ACCESS_SHARING_LEVEL',ds.get('ACCESS_SHARING_LEVEL'))
            check(security and access)
            if (security,access) != ('PUB','PUBLIC_OPEN'):
                check(restricted is not None and code not in restricted)
                restricted.add(code)
                continue
            scale = series.get('SCALE','')
            if k == 'WEO':
                unit = units.get(series.get('INDICATOR'),'')
                cutoff = actual.get((series.get('COUNTRY'),series.get('INDICATOR')),'')
            else:
                unit = series.get('UNIT','')
        if k == 'EER':
            unit = units.get(tuple(series.get(d) for d in dims[1:]),unit)
        observations = series.findall('{*}Obs')
        if not observations and k == 'WEO' and empty is not None:
            check(code not in empty and len(series) == 0)
            empty.add(code)
        for obs in observations:
            if TABLES[k][0]=='BIS':
                check(obs.get('OBS_CONF') == 'F')
            record = obs.attrib
            if 'REFERENCE_PERIOD' not in record and 'REFERENCE_PERIOD' in series.attrib:
                record = dict(record,REFERENCE_PERIOD=series.get('REFERENCE_PERIOD'))
            yield code, record, unit, scale, cutoff


def normalize(k, expected, raw, empty=None, restricted=None):
    keys = set(expected)
    seen = set()
    for code, row, unit, scale, cutoff in records(k,raw,empty,restricted):
        period = row['TIME_PERIOD'].replace('-M','-').replace('-Q','Q')
        freq = code.split('.')[{'OECD':1,'IMF':-1,'BIS':0}[TABLES[k][0]]]
        pattern = {'A':r'\d{4}', 'Q':r'\d{4}Q[1-4]', 'M':r'\d{4}-(?:0[1-9]|1[012])',
                   'D':r'\d{4}-\d{2}-\d{2}'}[freq]
        check(code in keys and re.fullmatch(pattern,period))
        if freq == 'D':
            datetime.fromisoformat(period)
        seen.add(code)
        value = row.get('OBS_VALUE')
        status = row.get('OBS_STATUS', row.get('STATUS',''))
        kind = 'reported'
        if value == 'NaN' and (status == 'M' or (k in ('EER','POLICY') and freq == 'D' and status == 'H')):
            value = None
        if value in ('',None):
            kind = 'missing'
        else:
            check(math.isfinite(float(value)))
            if k == 'WEO':
                if re.fullmatch(r'\d{4}',cutoff):
                    kind = 'observed' if period <= cutoff else 'estimate_or_forecast'
                else:
                    kind = 'unknown'
        yield (code,period,value,kind,unit,scale,status,row.get('REFERENCE_PERIOD',row.get('BASE_PER','')),
               cutoff,row.get('DERIVATION_TYPE',''))
    absent = empty if empty is not None else set()
    denied = restricted or set()
    check(not (seen & absent) and not ((seen | absent) & denied) and seen | absent | denied == keys)


def pack(db, folder, job, raw, stamp):
    k, selector, codes = job
    src = folder/'history.csv'
    empty, restricted = set(), set()
    with src.open('w',encoding='utf8',newline='') as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(normalize(k, codes, raw, empty, restricted))
    return encode_part(db, folder, job, src, stamp, address(k, selector), empty, restricted)


def encode_part(db, folder, job, src, stamp, request_url, empty, restricted):
    k, selector, codes = job
    out = folder/'history.parquet'
    db.execute("""CREATE OR REPLACE TEMP TABLE observations AS
                  SELECT *, amount::DOUBLE AS numeric_value FROM read_csv(?,header=true,all_varchar=true)""",[str(src)])
    count, unique, missing = db.execute("""SELECT count(*), count(distinct (series,period)),
                         count(*)-count(amount) FROM observations""").fetchone()
    check(count == unique)
    no_rows = set(codes) & empty
    excluded = set(codes) & restricted
    observed = {r[0] for r in db.execute('SELECT DISTINCT series FROM observations').fetchall()}
    check(observed == set(codes)-no_rows-excluded)
    db.execute("""COPY (SELECT * FROM observations ORDER BY series,period)
                  TO ? (FORMAT PARQUET, COMPRESSION ZSTD)""",[str(out)])
    check(db.execute("""SELECT count(*) FROM (SELECT * FROM observations
                     EXCEPT ALL SELECT * FROM read_parquet(?))""",[str(out)]).fetchone()[0] == 0)
    data = out.read_bytes()
    meta = dict(table=k, flow=TABLES[k][1], codes=codes, source=address(k,selector),
                request_url=request_url, empty_codes=sorted(no_rows), restricted_codes=sorted(excluded),
                rows=count, missing=missing, collected=stamp,
                released=None, sha256=digest(data))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer,'w') as z:
        z.writestr('rows.parquet',data)
        z.writestr('meta.json',json.dumps(meta))
    return buffer.getvalue()


def verify(path, name, job):
    check(digest(path.read_bytes()) == name[-68:-4])
    with zipfile.ZipFile(path) as z:
        meta = json.loads(z.read('meta.json'))
        check(meta['table'] == job[0] and meta['source'] == address(*job[:2]) and meta['codes'] == job[2])
        check(meta['sha256'] == digest(z.read('rows.parquet')))
    return meta


def batches(jobs, done):
    by_table = defaultdict(list)
    for pos, (k, selector, codes) in enumerate(jobs):
        if pos in done:
            continue
        key = k if k != 'EER' else selector[0]
        by_table[key].append(pos)
    groups = []
    for key, positions in by_table.items():
        cap = {'CPI':1200, 'WEO':2400, 'D':24, 'PPI':480, 'ER':850}.get(key, 1)
        batch = []
        count = 0
        for pos in positions:
            size = len(jobs[pos][2])
            if batch and count + size > cap:
                groups.append(batch)
                batch, count = [], 0
            batch.append(pos)
            count += size
        if batch:
            groups.append(batch)
    return sorted(groups)


def selection(jobs, batch):
    k, selector, _ = jobs[batch[0]]
    if len(batch)==1:
        return k, selector
    axis = {'CPI':0,'WEO':0,'EER':3,'PPI':0,'ER':0}[k]
    parts = selector.split('.')
    values = []
    for pos in batch:
        table, key, _ = jobs[pos]
        fields = key.split('.')
        check(table == k and len(fields)==len(parts) and
              all(x == y for i,(x,y) in enumerate(zip(fields,parts)) if i != axis))
        values.extend(fields[axis].split('+'))
    check(len(set(values)) == len(values) and all(values))
    parts[axis] = '+'.join(values)
    return k, '.'.join(parts)


def split_response(db, folder, jobs, batch, raw, stamp):
    k, selector = selection(jobs, batch)
    owners = {code:pos for pos in batch for code in jobs[pos][2]}
    check(len(owners) == sum(len(jobs[pos][2]) for pos in batch))
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        paths = {pos:Path(tmp)/f'{pos}.csv' for pos in batch}
        with ExitStack() as stack:
            writers = {pos:csv.writer(stack.enter_context(path.open('w',encoding='utf8',newline='')))
                       for pos,path in paths.items()}
            for writer in writers.values():
                writer.writerow(HEADER)
            empty, restricted = set(), set()
            for row in normalize(k, owners, raw, empty, restricted):
                writers[owners[row[0]]].writerow(row)
        return {pos:encode_part(db,folder,jobs[pos],path,stamp,address(k,selector),empty,restricted)
                for pos,path in paths.items()}


def run(limit, output=None, extra=False):
    check(0 <= limit <= 160)
    deadline = time.monotonic() + 80*60
    root = EXTRA_ROOT if extra else ROOT
    remote = root + '/chunks'
    with tempfile.TemporaryDirectory() as tmp, columns.connect() as db:
        folder = Path(tmp)
        files = rclone('lsf',root,'--files-only').splitlines()
        check(len(files) == 1 and re.fullmatch('[a-f0-9]{64}\\.zip',files[0]))
        path = folder/'inventory.zip'
        rclone('copyto',root+'/'+files[0],str(path))
        check(digest(path.read_bytes()) == files[0][:-4])
        jobs = extra_plan(inventory(path,EXTRA)) if extra else plan(inventory(path))
        entries = json.loads(rclone('lsjson', remote, '--files-only','--hash'))
        done = storage.index(entries,jobs)
        if done:
            pos = max(done)
            saved = folder/'latest.zip'
            rclone('copyto',remote+'/'+done[pos],str(saved))
            verify(saved,done[pos],jobs[pos])
        pending = {}
        skipped = set()
        calls = 0
        queue = batches(jobs, done)
        incomplete = False
        while queue and calls < limit and time.monotonic() < deadline:
            batch = queue.pop(0)
            k, selector = selection(jobs, batch)
            provider = TABLES[k][0]
            if provider in skipped:
                continue
            calls += 1
            try:
                raw = fetch(k, selector)
                pending.update(split_response(db,folder,jobs,batch,raw,datetime.now(UTC).isoformat()))
                del raw
            except (ValueError, KeyError, ET.ParseError, subprocess.CalledProcessError,
                    subprocess.TimeoutExpired) as error:
                network = isinstance(error,(subprocess.CalledProcessError,subprocess.TimeoutExpired))
                if network and getattr(error,'returncode',None) != 63:
                    skipped.add(provider)
                    print('Provider paused',k,type(error).__name__,flush=True)
                elif len(batch)>1:
                    mid = len(batch)//2
                    queue[:0] = [batch[:mid],batch[mid:]]
                    print('Splitting batch',k,flush=True)
                else:
                    incomplete = True
                    print('Validation pending',k,batch[0],type(error).__name__,flush=True)
            if len(pending) >= 10:
                storage.flush(folder,remote,jobs,pending,done)
                print('Checkpoint verified',len(done),'of',len(jobs),flush=True)
        storage.flush(folder,remote,jobs,pending,done)
        check(not incomplete and (not limit or len(done)==len(jobs) or calls==limit))
        if output:
            local = folder/'verified'
            names = list(done.values())
            for offset in range(0,len(names),24):
                filters = [arg for n in names[offset:offset+24] for arg in ('--include',n)]
                rclone('copy',remote,str(local),'--transfers','4',*filters)
            summary = defaultdict(lambda:[0]*8)
            for pos, job in enumerate(jobs):
                row = summary[job[0]]
                row[0] += len(job[2])
                row[1] += 1
                if pos in done:
                    meta = verify(local/done[pos],done[pos],job)
                    no_rows = len(meta.get('empty_codes',[]))
                    excluded = len(meta.get('restricted_codes',[]))
                    row[2] += len(job[2]) - no_rows - excluded
                    row[7] += excluded
                    row[6] += no_rows
                    row[3] += 1
                    row[4] += meta['rows']
                    row[5] += meta['missing']
            with output.open('x',encoding='utf-8-sig',newline='') as f:
                w = csv.writer(f)
                w.writerow('기관 표 대상계열 대상작업 관측행보유계열 완료작업 전체행 결측행 자료없음계열 공개제한계열'.split())
                for k, row in summary.items():
                    w.writerow([TABLES[k][0],k,*row])
        check(not skipped)
        print('History verified. Requests:',calls,'complete' if len(done)==len(jobs) else 'pending')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--limit',type=int,default=0)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--extra',action='store_true')
    args = parser.parse_args()
    try:
        run(args.limit,args.output,args.extra)
    except Exception as error:
        raise SystemExit('SDMX history stopped: ' + type(error).__name__) from None
