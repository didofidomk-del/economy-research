"""Serial BOJ initial-history collection, separate from the editorial archive."""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import tempfile
from urllib.parse import quote
import zipfile

import boj_pilot as pilot
import catalog_db
import columns
from international import BankBudget, CallLimit, check, digest, rclone

REMOTE = 'economy:boj-history'
MAX_URL = 1850
MAX_POINTS = 55000
MAX_CODES = 250


def split(rows):
    groups = defaultdict(list)
    seen = set()
    for agency, code, unit, freq, first, last in rows:
        check(agency and code and (agency, code) not in seen and freq in pilot.FREQUENCIES)
        seen.add((agency, code))
        unknown = not (first and last)
        if unknown:
            lo = hi = 0
        else:
            lo, hi = pilot.ordinal(freq, first), pilot.ordinal(freq, last)
            check(lo <= hi)
        groups[unknown, agency, freq].append((lo, hi, code, unit))
    check(seen)
    batches = []
    for (unknown, agency, freq), group in sorted(groups.items()):
        rank = 0
        length = len(pilot.request(agency, [], 250))
        codes = {}
        step = 7 if freq.startswith('WEEKLY') else 1
        for lo, hi, code, unit in sorted(group):
            cost = len(quote(code, safe='')) + 1
            if codes and (len(codes) >= (20 if unknown else MAX_CODES)
                          or length + cost > MAX_URL
                          or (1 + (max(end, hi) - begin) // step) * (len(codes)+1) > MAX_POINTS):
                batches.append((unknown, rank, (freq, agency, codes, len(codes))))
                rank += 1
                codes = {}
                length = len(pilot.request(agency, [], 250))
            if not codes:
                begin = end = lo
            end = max(end, hi)
            length += cost
            check(length <= MAX_URL)
            codes[code] = unit
        batches.append((unknown, rank, (freq, agency, codes, len(codes))))
    return [b[2] for b in sorted(batches, key=lambda b: b[:2])]


def catalog(db, folder, pinned=None):
    files = rclone('lsf', catalog_db.REMOTE, '--files-only').splitlines()
    name = max(n for n in files if re.fullmatch(catalog_db.PATTERN, n)
               and (not pinned or n[21:-8] == pinned))
    path = folder / 'catalog.parquet'
    rclone('copyto', catalog_db.REMOTE + '/' + name, str(path))
    check(digest(path.read_bytes()) == name[21:-8])
    rows = db.execute("""SELECT agency,code,unit,freq,first_date,last_date
                         FROM read_parquet(?) WHERE portal='BOJ'""", [str(path)]).fetchall()
    return name, split(rows)


def signature(jobs):
    return digest(json.dumps(jobs, ensure_ascii=False).encode())


def index(entries, jobs):
    done = {}
    for entry in entries:
        match = re.fullmatch(r'(\d+)-([a-f0-9]{64})-([a-f0-9]{32})-([a-f0-9]{64})\.zip', entry['Name'])
        check(match)
        pos = int(match[1])
        check(pos < len(jobs) and pos not in done and match[2] == signature(jobs[pos]))
        check(entry['Hashes']['md5'] == match[3])
        done[pos] = entry['Name']
    return done


def verify(folder, remote, name, job):
    path = folder / 'readback.zip'
    rclone('copyto', remote + '/' + name, str(path), '--ignore-times')
    check(digest(path.read_bytes()) == name[-68:-4])
    with zipfile.ZipFile(path) as z:
        meta = json.loads(z.read('meta.json'))
        check(meta['sha256'] == digest(z.read('rows.parquet')))
        check((meta['freq'], meta['agency'], meta['codes']) == (job[0], job[1], list(job[2])))
    return meta


def save(folder, remote, pos, job, raw):
    md5 = hashlib.md5(raw, usedforsecurity=False).hexdigest()
    name = f'{pos:06d}-{signature(job)}-{md5}-{digest(raw)}.zip'
    path = folder / 'batch.zip'
    path.write_bytes(raw)
    rclone('copyto', str(path), remote + '/' + name, '--immutable')
    verify(folder, remote, name, job)
    return name


def report(output, jobs, done):
    counts = defaultdict(lambda: [0,0,0,0])
    for pos, (freq, agency, codes, _) in enumerate(jobs):
        row = counts[agency, freq]
        row[0] += len(codes)
        row[1] += 1
        if pos in done:
            row[2] += len(codes)
            row[3] += 1
    with output.open('x', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['DB','주기','대상 계열','전체 작업','저장 계열','완료 작업'])
        for key, row in sorted(counts.items()):
            w.writerow([*key, *row])


def run(limit, output=None):
    check(0 <= limit <= 16)
    with tempfile.TemporaryDirectory() as tmp, columns.connect() as db:
        folder = Path(tmp)
        if limit:
            rclone('mkdir', REMOTE)
        active = rclone('lsf', REMOTE, '--dirs-only').splitlines()
        check(len(active) <= 1)
        pinned = active[0].rstrip('/') if active else None
        check(not active or re.fullmatch('[a-f0-9]{64}', pinned))
        name, jobs = catalog(db, folder, pinned)
        remote = REMOTE + '/' + name[21:-8]
        if limit:
            rclone('mkdir', remote)
        entries = json.loads(rclone('lsjson', remote, '--files-only', '--hash'))
        done = index(entries, jobs)
        if done:
            last = max(done)
            verify(folder, remote, done[last], jobs[last])
        budget = BankBudget(limit)
        for pos, job in enumerate(jobs):
            if not budget.remaining:
                break
            if pos in done:
                continue
            try:
                raw = pilot.pack(db, folder, job, budget)
            except CallLimit:
                break
            done[pos] = save(folder, remote, pos, job, raw)
        if output:
            report(output, jobs, done)
        print('Queue verified. API requests:', limit-budget.remaining,
              'complete' if len(done) == len(jobs) else 'pending')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--limit', type=int, default=0)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        run(args.limit, args.output)
    except Exception as error:
        raise SystemExit('BOJ queue stopped: ' + type(error).__name__) from None
