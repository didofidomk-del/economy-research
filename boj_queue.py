"""Serial BOJ initial-history collection, separate from the editorial archive."""
import argparse
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json
from pathlib import Path
import re
import tempfile
import time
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


def split(rows, spans=None):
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
        if spans is not None:
            spans[agency, code] = (lo, hi) if not unknown else None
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


def catalog(db, folder, pinned=None, spans=None):
    files = rclone('lsf', catalog_db.REMOTE, '--files-only').splitlines()
    name = max(n for n in files if re.fullmatch(catalog_db.PATTERN, n)
               and (not pinned or n[21:-8] == pinned))
    path = folder / 'catalog.parquet'
    rclone('copyto', catalog_db.REMOTE + '/' + name, str(path))
    check(digest(path.read_bytes()) == name[21:-8])
    rows = db.execute("""SELECT agency,code,unit,freq,first_date,last_date
                         FROM read_parquet(?) WHERE portal='BOJ'""", [str(path)]).fetchall()
    return name, split(rows, spans)


def requests(jobs, done, spans):
    """Group compatible pending jobs without changing immutable archive IDs."""
    groups = defaultdict(list)
    for pos, (freq, agency, codes, _) in enumerate(jobs):
        if pos not in done:
            groups[freq, agency].append(pos)
    batches = []
    for (freq, agency), positions in groups.items():
        batch = []
        codes = {}
        bounds = []
        for pos in positions:
            addition = jobs[pos][2]
            extra = [spans[agency, c] for c in addition]
            candidate = codes | addition
            interval = bounds + extra
            if batch and (len(candidate) > MAX_CODES or None in interval
                          or len(pilot.request(agency, candidate, MAX_CODES)) > 5400
                          or (max(x[1] for x in interval) - min(x[0] for x in interval) + 1)
                          * len(candidate) > MAX_POINTS):
                batches.append(batch)
                batch, codes, bounds = [], {}, []
            batch.append(pos)
            codes.update(addition)
            bounds.extend(extra)
        batches.append(batch)
    return sorted(batches)


def fetch_batch(db, folder, jobs, batch, budget):
    freq, agency = jobs[batch[0]][:2]
    codes = {c: unit for pos in batch for c, unit in jobs[pos][2].items()}
    rows = pilot.collect(freq, agency, codes, budget)
    stamp = pilot.datetime.now(pilot.UTC).isoformat()
    return {pos: pilot.pack_rows(db, folder, jobs[pos],
                                 [r for r in rows if r[0] in jobs[pos][2]], stamp)
            for pos in batch}


class HistoryBudget(BankBudget):
    def __init__(self, limit, deadline):
        super().__init__(limit)
        self.deadline = deadline

    def get(self, address):
        if self.remaining <= 0 or time.monotonic() >= self.deadline:
            raise CallLimit('End of history window')
        time.sleep(6)
        return super().get(address)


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


def flush(folder, remote, jobs, pending, done):
    if not pending:
        return
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        outgoing = Path(tmp) / 'out'
        incoming = Path(tmp) / 'in'
        outgoing.mkdir()
        names = {}
        for pos, raw in pending.items():
            check(pos not in done)
            md5 = hashlib.md5(raw, usedforsecurity=False).hexdigest()
            name = f'{pos:06d}-{signature(jobs[pos])}-{md5}-{digest(raw)}.zip'
            (outgoing / name).write_bytes(raw)
            names[pos] = name
        rclone('copy', str(outgoing), remote, '--immutable', '--no-traverse', '--transfers', '2')
        filters = [arg for n in names.values() for arg in ('--include', n)]
        rclone('copy', remote, str(incoming), '--transfers', '2', *filters)
        for pos, name in names.items():
            check((incoming / name).read_bytes() == pending[pos])
        done.update(names)
        pending.clear()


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
    check(0 <= limit <= 640)
    deadline = time.monotonic() + 220*60
    with tempfile.TemporaryDirectory() as tmp, columns.connect() as db:
        folder = Path(tmp)
        if limit:
            rclone('mkdir', REMOTE)
        active = rclone('lsf', REMOTE, '--dirs-only').splitlines()
        check(len(active) <= 1)
        pinned = active[0].rstrip('/') if active else None
        check(not active or re.fullmatch('[a-f0-9]{64}', pinned))
        spans = {}
        name, jobs = catalog(db, folder, pinned, spans)
        remote = REMOTE + '/' + name[21:-8]
        if limit:
            rclone('mkdir', remote)
        entries = json.loads(rclone('lsjson', remote, '--files-only', '--hash'))
        done = index(entries, jobs)
        if done:
            last = max(done)
            verify(folder, remote, done[last], jobs[last])
        budget = HistoryBudget(limit, deadline)
        batches = requests(jobs, done, spans)
        print('Stored',len(done),'of',len(jobs),'pending batches',len(batches),flush=True)
        failures = drain(batches, budget,
                         lambda b: fetch_batch(db, folder, jobs, b, budget),
                         lambda p: flush(folder, remote, jobs, p, done))
        if output:
            report(output, jobs, done)
            print('Remaining batches:', len(requests(jobs, done, spans)))
        print('Queue verified. API requests:', limit-budget.remaining,
              'complete' if len(done) == len(jobs) else 'pending')
        check(not failures)


def drain(batches, budget, collect, upload):
    # Only Drive I/O runs concurrently. BOJ requests always use one serial caller.
    queue = deque(batches)
    pending, failures = {}, []
    transfer = None
    with ThreadPoolExecutor(max_workers=1) as worker:
        try:
            while queue and budget.remaining:
                if transfer and transfer.done():
                    transfer.result()
                    transfer = None
                batch = queue.popleft()
                try:
                    pending.update(collect(batch))
                except CallLimit:
                    break
                except (ValueError, KeyError) as exc:
                    import traceback
                    frames = traceback.extract_tb(exc.__traceback__)
                    frame = frames[-2] if frames[-1].name=='check' else frames[-1]
                    print('Validation issue',batch[0],len(batch),type(exc).__name__,
                          frame.name,frame.lineno,flush=True)
                    if len(batch)>1:
                        queue.extendleft([ [i] for i in reversed(batch) ])
                    else:
                        failures.append(batch[0])
                        if len(failures)==2 and len(queue)>1:
                            queue.rotate(-(len(queue)//2))
                    if len(failures)>=3:
                        break
                    continue
                if len(pending)>=8:
                    if transfer:
                        transfer.result()
                    transfer = worker.submit(upload, pending)
                    pending = {}
        finally:
            if transfer:
                transfer.result()
            if pending:
                upload(pending)
    return failures


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--limit', type=int, default=0)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        run(args.limit, args.output)
    except Exception as error:
        raise SystemExit('BOJ queue stopped: ' + type(error).__name__) from None
