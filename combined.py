"""Build an independent local viewer from two verified archives."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import columns
import explore
import international as archive

COUNTRY = dict(KOR='한국', USA='미국', JPN='일본', KR='한국', US='미국', JP='일본')
LABELS = dict(NGDP_RPCH='실질 GDP 성장률', PCPIPCH='연평균 소비자물가 상승률',
              LUR='실업률', BCA_NGDPD='경상수지/GDP', GGXWDG_NGDP='일반정부 총부채/GDP',
              LI='경기선행지수', BCICP='기업신뢰지수', CCICP='소비자신뢰지수',
              STRDCLUCON='무담보 익일물 콜금리 평균', STRDCLUCONH='무담보 익일물 콜금리 최고',
              STRDCLUCONL='무담보 익일물 콜금리 최저', STRDCLUCV='무담보 익일물 콜 거래액',
              FXERD01='엔·달러 환율 도쿄 09시', FXERD04='엔·달러 환율 도쿄 17시',
              MAM1YAM2M2MO='M2 평잔 전년동월비', MAM1YAM3M3MO='M3 평잔 전년동월비')
SECTORS = dict(H='가계·비영리', G='정부', C='전체 비금융', P='민간 비금융', N='비금융기업')


def describe(k, code):
    d = code.split('.')
    if k in archive.BANK:
        return '일본 ' + LABELS[code], '월간' if k == 'MD02' else '일간'
    if k == 'WEO':
        return COUNTRY[d[0]] + ' ' + LABELS[d[1]], '연간'
    if k == 'CPI':
        return COUNTRY[d[0]] + ' 소비자물가 전년동월비', '월간'
    if k == 'CLI':
        return COUNTRY[d[0]] + ' ' + LABELS[d[2]], '월간'
    if k == 'EER':
        return COUNTRY[d[3]] + ' ' + dict(N='명목', R='실질')[d[1]] + ' 광의 실효환율', '월간'
    return COUNTRY[d[1]] + ' ' + SECTORS[d[2]] + (' 신용/GDP' if k == 'TC' else ' 원리금상환비율'), '분기'


def observed(k, rows):
    result = {}
    org = 'BOJ' if k in archive.BANK else archive.TABLES[k][0]
    for code, period, value, kind, unit, cutoff in rows:
        if kind in ('missing', 'estimate_or_forecast'):
            continue
        archive.check(kind == 'observed' and value is not None and (not cutoff or period <= cutoff))
        key = '/'.join((org, k, code))
        if key not in result:
            label, mode = describe(k, code)
            result[key] = dict(org=org, label=label, mode=mode, unit=unit, url=archive.url(k), points={})
        line = result[key]
        archive.check(line['unit'] == unit and period not in line['points'])
        line['points'][period] = value
    return result


def payload(content):
    raw = content.split(b'<script id="payload" type="application/json">', 1)[1].split(b'</script>', 1)[0]
    return json.loads(raw)


def refresh(dest):
    local_lib = Path(__file__).parent / '.private' / 'columnlib'
    if local_lib.is_dir() and str(local_lib) not in sys.path:
        sys.path.append(str(local_lib))
    base = (dest / explore.LATEST).read_bytes()
    gate = json.loads(archive.rclone('cat', 'economy:editorial/economy-status.txt'))
    packet = archive.rclone('cat', 'economy:editorial/economy-latest.txt').encode()
    archive.check(gate['status'] == 'ready' and archive.digest(packet) == gate['sha256'])
    archive.check(archive.digest(base) == json.loads(packet)['explorer_sha256'])
    dataset = payload(base)
    archive.check(len(dataset['data']) == 232 and dataset['version'] == gate['version'])
    names = archive.rclone('lsf', archive.REMOTE, '--files-only').splitlines()
    latest = max(n for n in names if re.fullmatch(r'\d{20}-[a-f0-9]{64}\.json', n))
    raw = archive.rclone('cat', archive.REMOTE + '/' + latest).encode()
    archive.check(archive.digest(raw) == latest[21:-5])
    parts = json.loads(raw)
    archive.check(set(parts) == set(archive.TABLES) | set(archive.BANK))
    target = dest / 'economy-combined.html'
    with tempfile.TemporaryDirectory(dir=dest) as tmp, columns.connect() as db:
        folder = Path(tmp)
        args = []
        for k, part in parts.items():
            name = part['file']
            archive.check(re.fullmatch(k + r'-[a-f0-9]{64}\.parquet', name) and part['source'] == archive.url(k))
            args.extend(['--include', name])
        archive.rclone('copy', archive.REMOTE, str(folder), *args)
        for k, part in parts.items():
            name = part['file']
            path = folder / name
            archive.check(archive.digest(path.read_bytes()) == name[len(k)+1:-8])
            rows = db.execute('SELECT * FROM read_parquet(?) ORDER BY series, period', [str(path)]).fetchall()
            dataset['data'].update(observed(k, rows))
        archive.check(len(dataset['data']) == 297)
        dataset['archive'] = latest
        dataset['collected'] = min(p['collected'] for p in parts.values())[:10]
        stage = folder / target.name
        stage.write_bytes(explore.render(dataset))
        archive.check(payload(stage.read_bytes()) == dataset)
        os.replace(stage, target)


if __name__ == '__main__':
    refresh(Path(sys.argv[1]))
