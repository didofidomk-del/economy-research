"""Resumable discovery of SDMX series identifiers, separate from observations."""
import argparse
from collections import defaultdict
from collections import Counter
import csv
from datetime import UTC, datetime
import io
import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET

import boj_queue as storage
import international as intl
from international import check, digest, rclone
import provider_catalog as catalog

REMOTE = 'economy:flow-inventory'
EXTRA = ('dcd-public','sti-public','archive')
FIELDS = ('agencyID','id','version')
FIRST = {'BIS':['WS_CBPOL','WS_CREDIT_GAP','WS_CBTA'],
         'IMF':['ER','PPI','QNEA'],
         'OECD':['DSD_STES@DF_FINMARK','DSD_STES@DF_MONAGG','DSD_KEI@DF_KEI']}


def base(org, branch):
    check(org in catalog.FLOW)
    if branch:
        check(org == 'OECD' and branch in EXTRA)
        return 'https://sdmx.oecd.org/' + branch + '/rest/'
    return catalog.FLOW[org].split('dataflow/')[0]


def identifiers(values):
    check(len(values) == 3 and all(re.fullmatch(r'[a-zA-Z0-9_@.-]+',v)
                                  and v not in ('.','..') for v in values))
    return tuple(values)


def fields(element):
    return identifiers([element.attrib[k] for k in FIELDS])


def plan(docs):
    external = {}
    for branch in EXTRA:
        for f in intl.xml(docs[branch]).findall('.//{*}Dataflow'):
            ref = f.find('{*}Structure/{*}Ref')
            if ref is not None:
                external[branch, fields(f)] = fields(ref)
    jobs = defaultdict(list)
    seen = set()
    skip = {(v[0],tuple(v[1].split(','))) for v in intl.TABLES.values()}
    for org in FIRST:
        for f in intl.xml(docs[org]).findall('.//{*}Dataflow'):
            flow = fields(f)
            check((org, flow) not in seen)
            seen.add((org, flow))
            if (org, flow) in skip:
                continue
            ref = f.find('{*}Structure/{*}Ref')
            branch = ''
            if ref is None:
                check(org == 'OECD')
                branch, = [b for b in EXTRA if f.get('structureURL') ==
                           base(org,b)+'dataflow/'+'/'.join(flow)]
                structure = external[branch,flow]
            else:
                structure = fields(ref)
            jobs[org].append((org,branch,flow,structure))
    check(skip <= seen)
    for org, items in jobs.items():
        def rank(job):
            name = job[2][1]
            return (FIRST[org].index(name) if name in FIRST[org] else len(FIRST[org]),
                    'VINTAGE' in name,job[1],job[3],job[2])
        items.sort(key=rank)
    return [j for group in itertools.zip_longest(*(jobs[o] for o in FIRST)) for j in group if j]


def urls(job):
    org, branch, flow, ref = job
    root = base(org,branch)
    return (root+'datastructure/'+'/'.join(identifiers(ref))+'?references=none',
            root+'data/'+','.join(identifiers(flow))+
            ('/?lastNObservations=1' if org=='OECD' else '/all?detail=serieskeysonly'))


def extract(job, dims, raw):
    org, _, (agency, table, version), _ = job
    if org == 'BIS':
        rows = (s.attrib for s in intl.xml(raw).findall('.//{*}Series'))
    else:
        csv.field_size_limit(4000000)
        rows = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
        check(rows.fieldnames[:1+len(dims)] == ['DATAFLOW',*dims])
    codes = set()
    for row in rows:
        if org != 'BIS':
            check(row['DATAFLOW'] == f'{agency}:{table}({version})')
        parts = [row[d] for d in dims]
        check(all(part and '.' not in part and not any(c in part for c in '\r\n') for part in parts))
        code = '.'.join(parts)
        check(code not in codes)
        codes.add(code)
    check(codes)
    return sorted(codes)


def pack(job, dims, raw, stamp):
    codes = extract(job,dims,raw)
    meta = dict(job=job, dimensions=dims, count=len(codes), sources=urls(job), collected=stamp)
    data = io.BytesIO()
    with zipfile.ZipFile(data,'w',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('meta.json',json.dumps(meta))
        z.writestr('keys.txt','\n'.join(codes))
    return data.getvalue()


class QueryIssue(ValueError):
    """A non-transient response that needs review, without response content."""


def fetch(url, csv_format):
    time.sleep(6)
    args = ['curl.exe' if os.name=='nt' else 'curl','-q','-fsSL','--compressed',
            '--proto','=https','--proto-redir','=https','--max-time','90','--max-filesize','40000000']
    if csv_format:
        args += ['-H','Accept: text/csv']
    result = subprocess.run(args+['--write-out','%{http_code}',url],timeout=100,capture_output=True)
    if result.returncode:
        if result.returncode == 28 and csv_format:
            raise QueryIssue('계열 응답 시간 초과')
        if result.returncode == 63:
            raise QueryIssue('응답 크기 상한 초과')
        if result.stdout[-3:] in (b'400',b'404',b'410',b'413',b'422'):
            raise QueryIssue('HTTP ' + result.stdout[-3:].decode('ascii'))
        raise subprocess.CalledProcessError(result.returncode,'curl')
    check(result.stdout[-3:]==b'200')
    return result.stdout[:-3]


CAPS = {'OECD':48,'BIS':48,'IMF':72}


def reserve_oecd(folder):
    # Runs are serialized by the inventory workflow. Protect against late starts
    # and manual restarts even if the earlier worker was interrupted.
    remote = REMOTE+'/limits'
    rclone('mkdir',remote)
    stamp = 'oecd.txt'
    target = remote+'/'+stamp
    if stamp in rclone('lsf',remote,'--files-only').splitlines():
        if time.time() < int(rclone('cat',target)):
            return False
    until = str(int(time.time())+100*60)
    local = folder/stamp
    local.write_text(until,encoding='ascii')
    rclone('copyto',str(local),target,'--ignore-times')
    check(rclone('cat',target)==until)
    return True


def eligible(used, org, cost, limit):
    return used[org]+cost <= CAPS[org] and sum(used.values())+cost <= limit


def previous_structures(jobs, done):
    result = {}
    for pos in sorted(done):
        result[urls(jobs[pos])[0]] = pos
    return result


def restore_dimensions(folder, remote, name, job):
    path = folder/'prior.zip'
    rclone('copyto',remote+'/'+name,str(path),'--ignore-times')
    check(digest(path.read_bytes()) == name[-68:-4])
    with zipfile.ZipFile(path) as z:
        meta = json.loads(z.read('meta.json'))
    check(meta['job']==job and meta['sources'][0]==urls(job)[0])
    dims = meta['dimensions']
    check(dims and len(dims)==len(set(dims)))
    return dims


def report(path, folder, jobs, done, review):
    local = folder/'verified'
    notes = folder/'reasons'
    if review:
        rclone('copy',REMOTE+'/review',str(notes),'--transfers','4')
    names = list(done.values())
    for offset in range(0,len(names),24):
        filters = [arg for n in names[offset:offset+24] for arg in ('--include',n)]
        rclone('copy',REMOTE+'/keys',str(local),'--transfers','4',*filters)
    rows = []
    for pos, job in enumerate(jobs):
        count = None
        if pos in done:
            file = local/done[pos]
            check(digest(file.read_bytes()) == done[pos][-68:-4])
            with zipfile.ZipFile(file) as z:
                meta = json.loads(z.read('meta.json'))
                keys = z.read('keys.txt').decode().splitlines()
                count = len(keys)
                check(meta['job']==job and count==meta['count']==len(set(keys)) and count>0)
        status = '확인' if count else '검토 필요' if pos in review else '대기'
        reason = ''
        if pos in review:
            reason = (notes/(str(pos)+'.txt')).read_text(encoding='utf8')
            if ' · ' not in reason:
                reason = '이전 검증 오류 ('+reason+')'
        rows.append([job[0],*job[2],*job[3],status,count,urls(job)[1],reason])
    with path.open('x',encoding='utf-8-sig',newline='') as f:
        w = csv.writer(f)
        w.writerow('기관 제공자 통계표 버전 구조제공자 구조코드 구조버전 상태 계열수 출처 검토사유'.split())
        w.writerows(map(catalog.safe,rows))


def run(limit, output=None):
    check(0<=limit<=sum(CAPS.values()))
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        name, = rclone('lsf',REMOTE,'--files-only').splitlines()
        check(re.fullmatch(r'[a-f0-9]{64}\.json',name))
        raw = rclone('cat',REMOTE+'/'+name).encode()
        check(digest(raw)==name[:-5])
        jobs = json.loads(raw)
        remote = REMOTE+'/keys'
        done = storage.index(json.loads(rclone('lsjson',remote,'--files-only','--hash')),jobs)
        review = {int(n[:-4]) for n in rclone('lsf',REMOTE+'/review','--files-only').splitlines()
                  if re.fullmatch(r'\d+\.txt',n)} - done.keys()
        cache, pending, blocked = {}, {}, set()
        previous = previous_structures(jobs,done)
        used = Counter()
        cooldown = False
        end = time.monotonic()+35*60
        for pos, job in enumerate(jobs):
            if pos in done or pos in review or job[0] in blocked:
                continue
            structure, endpoint = urls(job)
            if time.monotonic()>=end or sum(used.values())>=limit:
                break
            org = job[0]
            if not eligible(used,org,1+(structure not in cache and structure not in previous),limit):
                continue
            if org=='OECD' and not used[org]:
                if cooldown or not reserve_oecd(folder):
                    cooldown = True
                    continue
            if structure not in cache and structure in previous:
                prior = previous[structure]
                cache[structure] = restore_dimensions(folder,remote,done[prior],jobs[prior])
            stage = '구조 조회'
            try:
                if structure not in cache:
                    used[org] += 1
                    cache[structure] = catalog.dimensions(fetch(structure,False),dict(zip(FIELDS,job[3])))
                stage = '계열 조회'
                used[org] += 1
                body = fetch(endpoint,True)
                stage = '계열 검증'
                pending[pos] = pack(job,cache[structure],body,datetime.now(UTC).isoformat())
            except (ValueError,KeyError,csv.Error,IndexError,TypeError) as error:
                note = folder/(str(pos)+'.txt')
                detail = str(error) if isinstance(error,QueryIssue) else type(error).__name__
                note.write_text(stage+' · '+detail,encoding='utf8')
                rclone('copyto',str(note),REMOTE+'/review/'+note.name,'--immutable')
                review.add(pos)
            except (subprocess.SubprocessError, ET.ParseError) as error:
                print('Provider paused',org,pos,type(error).__name__,
                      getattr(error,'returncode',None),flush=True)
                blocked.add(job[0])
            if len(pending)>=6:
                storage.flush(folder,remote,jobs,pending,done)
        storage.flush(folder,remote,jobs,pending,done)
        if output:
            report(output,folder,jobs,done,review)
        if cooldown:
            print('OECD window reserved, skipping this provider')
        print('Inventory requests:',dict(used))
        check(not blocked)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--limit',type=int,default=0)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    try:
        run(args.limit,args.output)
    except Exception as error:
        raise SystemExit('Inventory stopped: '+type(error).__name__) from None
