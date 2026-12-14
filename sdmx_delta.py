"""Append-only revisions against pinned SDMX extension partitions."""
import argparse
from datetime import UTC, datetime
import gzip
import json
from pathlib import Path
import re
import tempfile
import zipfile

import sdmx_history as h
from international import check, digest, rclone


def read_rows(db, folder, path, job):
    meta = h.verify(path, path.name, job)
    part = folder/'read.parquet'
    with zipfile.ZipFile(path) as z:
        part.write_bytes(z.read('rows.parquet'))
    rows = db.execute('SELECT '+','.join(h.HEADER)+' FROM read_parquet(?)',
                      [str(part)]).fetchall()
    data = {row[:2]:row[2:] for row in rows}
    check(len(data) == len(rows) == meta['rows'])
    return data, meta


def state_hash(data):
    import hashlib
    result = hashlib.sha256()
    for key in sorted(data):
        result.update(json.dumps(key+data[key],separators=(',',':')).encode()+b'\n')
    return result.hexdigest()


def build(old, new, parent, meta):
    check(old.keys() <= new.keys())
    changes = [key+value for key,value in sorted(new.items()) if old.get(key) != value]
    if not changes:
        return None
    doc = dict(parent=parent, collected=meta['collected'], released=meta['released'],
               source=meta['source'], changes=changes, result=state_hash(new))
    return gzip.compress(json.dumps(doc,separators=(',',':')).encode(),mtime=0)


def replay(data, blob, parent, source, stamp, codes):
    doc = json.loads(gzip.decompress(blob))
    check(doc['parent']==parent and doc['source']==source and doc['changes'])
    check(datetime.fromisoformat(doc['collected']) > datetime.fromisoformat(stamp))
    restored = data.copy()
    seen = set()
    for row in doc['changes']:
        key = tuple(row[:2])
        check(len(row)==len(h.HEADER) and key not in seen and key[0] in codes and key[1])
        seen.add(key)
        restored[key] = tuple(row[2:])
    check(state_hash(restored)==doc['result'])
    return restored, doc['collected']


def restore(folder, remote, job, base, data, meta):
    names = sorted(rclone('lsf',remote,'--files-only').splitlines())
    parent, stamp = base, meta['collected']
    codes = set(job[2])-set(meta.get('restricted_codes',[]))
    for i,name in enumerate(names,1):
        check(re.fullmatch(f'{i:08d}-[a-f0-9]{{64}}[.]gz',name))
        path = folder/'revision.gz'
        rclone('copyto',remote+'/'+name,str(path),'--ignore-times')
        blob = path.read_bytes()
        check(digest(blob)==name[9:-3])
        data, stamp = replay(data,blob,parent,meta['source'],stamp,codes)
        parent = digest(blob)
    return data, parent, len(names), stamp


def run(positions=None):
    root = h.EXTRA_ROOT
    with tempfile.TemporaryDirectory() as tmp, h.columns.connect() as db:
        folder = Path(tmp)
        name, = rclone('lsf',root,'--files-only').splitlines()
        check(re.fullmatch('[a-f0-9]{64}[.]zip',name))
        path = folder/'inventory.zip'
        rclone('copyto',root+'/'+name,str(path))
        check(digest(path.read_bytes())==name[:-4])
        jobs = h.extra_plan(h.inventory(path,h.EXTRA))
        if positions is not None:
            check(positions and all(0 <= pos < len(jobs) for pos in positions))
        chunks = root+'/chunks'
        files = h.storage.index(json.loads(rclone('lsjson',chunks,'--files-only','--hash')),jobs)
        if positions is None:
            check(len(files)==len(jobs))
            sweep(db,folder,jobs,chunks,files)
            return
        for pos in dict.fromkeys(positions):
            with tempfile.TemporaryDirectory(dir=folder) as part:
                refresh(db,Path(part),jobs[pos],pos,chunks,files[pos])


def sweep(db, folder, jobs, chunks, files):
    cache = folder/'chunks'
    h.subprocess.run(['rclone','copy',chunks,str(cache),'--transfers','4'],
                     timeout=600,check=True,capture_output=True)
    revisions = h.EXTRA_ROOT+'/revisions'
    rclone('mkdir',revisions)
    dirs = rclone('lsf',revisions,'--dirs-only').splitlines()
    check(len(set(dirs))==len(dirs) and all(re.fullmatch('[a-f0-9]{64}/',d) for d in dirs))
    queue = h.batches(jobs,{})
    calls = 0
    totals = [0]*4
    while queue:
        batch = queue.pop(0)
        k, selector = h.selection(jobs,batch)
        calls += 1
        print('Checking',k,batch[0],len(batch),flush=True)
        try:
            raw = h.fetch(k,selector)
            parts = h.split_response(db,folder,jobs,batch,raw,datetime.now(UTC).isoformat())
            del raw
        except (ValueError,h.subprocess.CalledProcessError) as exc:
            if len(batch)==1 or getattr(exc,'returncode',63)!=63:
                raise
            mid = len(batch)//2
            queue[:0] = [batch[:mid],batch[mid:]]
            continue
        for pos in batch:
            path = cache/files[pos]
            exists = path.name[-68:-4]+'/' in dirs
            values = compare(db,folder,jobs[pos],pos,path,parts.pop(pos),exists)
            totals = [a+b for a,b in zip(totals,values)]
    print('Sweep verified',len(files),'requests',calls,'rows, additions, revisions, bytes',*totals)


def refresh(db, folder, job, pos, chunks, filename):
    path = folder/filename
    rclone('copyto',chunks+'/'+path.name,str(path))
    raw = h.fetch(*job[:2])
    packed = h.pack(db,folder,job,raw,datetime.now(UTC).isoformat())
    return compare(db,folder,job,pos,path,packed,True)


def compare(db, folder, job, pos, path, packed, exists):
    initial, meta = read_rows(db,folder,path,job)
    base = digest(path.read_bytes())
    remote = h.EXTRA_ROOT+'/revisions/'+base
    args = folder, remote, job, base, initial, meta
    if exists:
        rclone('mkdir',remote)
        old, parent, count, stamp = restore(*args)
    else:
        old, parent, count, stamp = initial, base, 0, meta['collected']
    latest = folder/(digest(packed)+'.zip')
    latest.write_bytes(packed)
    new, info = read_rows(db,folder,latest,job)
    check(info['restricted_codes']==meta.get('restricted_codes',[]))
    blob = build(old,new,parent,info)
    if blob:
        if not exists:
            rclone('mkdir',remote)
        codes = set(job[2])-set(info['restricted_codes'])
        check(replay(old,blob,parent,meta['source'],stamp,codes)[0]==new)
        path = folder/f'{count+1:08d}-{digest(blob)}.gz'
        path.write_bytes(blob)
        check(len(rclone('lsf',remote,'--files-only').splitlines())==count)
        rclone('copyto',str(path),remote+'/'+path.name,'--immutable')
        restored, head, size, _ = restore(*args)
        check(restored==new and head==digest(blob) and size==count+1)
    revised = sum(old[k]!=new[k] for k in old)
    print(job[0],pos,'verified',len(new),'added',len(new)-len(old),
          'revised',revised,'bytes',len(blob or b''),flush=True)
    return len(new),len(new)-len(old),revised,len(blob or b'')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('positions',type=int,nargs='*')
    parser.add_argument('--all',action='store_true')
    args = parser.parse_args()
    if args.all == bool(args.positions):
        parser.error('Choose positions or --all')
    try:
        run(None if args.all else args.positions)
    except Exception as exc:
        raise SystemExit('Revision check stopped: '+type(exc).__name__) from None
