"""Build an independent local viewer from two verified archives."""
import csv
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
              FXERD02='엔·달러 환율 장중 최고', FXERD03='엔·달러 환율 장중 최저',
              FXERD05='엔·달러 중심환율', FXERD06='엔·달러 현물 거래액', FXERD07='엔·달러 스왑 거래액',
              FXERD31='달러·유로 환율 도쿄 09시', FXERD34='달러·유로 환율 도쿄 17시',
              FXERD32='달러·유로 환율 장중 최고', FXERD33='달러·유로 환율 장중 최저',
              FXERD35='달러·유로 현물 거래액', FXERD36='달러·유로 스왑 거래액', FXERD39='엔화 지수',
              FXERM03='엔·달러 환율 월중 최고', FXERM05='엔·달러 환율 월중 최저',
              FXERM06='엔·달러 환율 17시 월말', FXERM07='엔·달러 환율 17시 월평균',
              FXERM08='엔·달러 중심환율 월말', FXERM09='엔·달러 중심환율 월평균',
              FXERM11='엔·달러 현물 거래액 월평균', FXERM15='엔·달러 스왑 거래액 월평균',
              MAM1YAM2M2MO='M2 평잔 전년동월비', MAM1YAM3M3MO='M3 평잔 전년동월비')
SECTORS = dict(H='가계·비영리', G='정부', C='전체 비금융', P='민간 비금융', N='비금융기업')


def describe(k, code):
    d = code.split('.')
    if k in archive.BANK:
        return '일본 ' + LABELS[code], '월간' if k == 'MD02' or code.startswith('FXERM') else '일간'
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
            result[key] = dict(org=org, label=label, mode=mode, unit=unit,
                               url=archive.url(k, code.startswith('FXERM')), points={})
        line = result[key]
        archive.check(line['unit'] == unit and period not in line['points'])
        line['points'][period] = value
    return result


def payload(content):
    raw = content.split(b'<script id="payload" type="application/json">', 1)[1].split(b'</script>', 1)[0]
    return json.loads(raw)


def report(path, older, newer, before, after):
    categories = {'new': '신규', 'status': '상태 변경', 'revision': '수치 수정'}
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        out = csv.writer(stream)
        out.writerow('이전버전UTC 현재버전UTC 표 계열 항목 구분 기간 이전값 현재값 이전상태 현재상태 단위 행수 결측수'.split())
        for k in sorted(after):
            existing = {r[0] for r in before[k]}
            added = {}
            for kind, code, period, *values in archive.changes(before[k], after[k]):
                if code not in existing:
                    stats = added.setdefault(code, [period, period, 0, 0, values[-1]])
                    stats[1] = period
                    stats[2] += 1
                    stats[3] += int(values[1] is None)
                    continue
                out.writerow([older[:14], newer[:14], k, code, describe(k, code)[0],
                              categories[kind], period, *values, 1, int(values[1] is None)])
            for code, (start, end, count, missing, unit) in added.items():
                out.writerow([older[:14], newer[:14], k, code, describe(k, code)[0],
                              '계열 추가', start + ' ~ ' + end, '', '', '', '', unit, count, missing])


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
    versions = sorted(n for n in names if re.fullmatch(r'\d{20}-[a-f0-9]{64}\.json', n))
    latest = versions[-1]
    target = dest / 'economy-combined.html'
    with tempfile.TemporaryDirectory(dir=dest) as tmp, columns.connect() as db:
        folder = Path(tmp)
        parts, tables = archive.restore(db, folder / 'tables', latest)
        for k, rows in tables.items():
            dataset['data'].update(observed(k, rows))
        expected = archive.BANK['FM08'] if 'monthly_source' in parts['FM08'] else 'FXERD01,FXERD04'
        archive.check({r[0] for r in tables['FM08']} == set(expected.split(',')))
        archive.check(len(dataset['data']) == 295 + len(expected.split(',')))
        dataset['archive'] = latest
        dataset['collected'] = min(p['collected'] for p in parts.values())[:10]
        stage = folder / target.name
        stage.write_bytes(explore.render(dataset))
        archive.check(payload(stage.read_bytes()) == dataset)
        if len(versions) >= 2:
            older = versions[-2]
            _, before = archive.restore(db, folder / 'previous', older)
            diff = folder / 'international-changes.csv'
            report(diff, older, latest, before, tables)
            os.replace(diff, dest / diff.name)
        os.replace(stage, target)


if __name__ == '__main__':
    refresh(Path(sys.argv[1]))
