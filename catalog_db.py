"""Private searchable metadata. A dataflow is not an observation series."""
import argparse
import csv
from datetime import datetime
import io
import json
from pathlib import Path
import re
import tempfile
import zipfile

import columns
import provider_catalog as catalog
from international import check, digest, rclone

REMOTE = 'economy:catalog'
PATTERN = r'\d{20}-[a-f0-9]{64}\.parquet'
HEADER = '포털 제공자 유형 코드 버전 이름 단위 주기 시작 종료 갱신일 출처 수집UTC'.split()


def build(db, source, folder):
    normalized = folder / 'index.csv'
    with zipfile.ZipFile(source) as z, normalized.open('w', encoding='utf8', newline='') as out:
        meta = json.loads(z.read('counts.json'))
        created = datetime.fromisoformat(meta['created'])
        check(created.utcoffset() is not None and created.utcoffset().total_seconds() == 0)
        expected = meta['counts']
        check(set(expected) == set(catalog.FLOW) | {'BOJ.' + k for k in catalog.DATABASES})
        w = csv.writer(out)
        w.writerow('portal agency kind code edition title unit freq first_date last_date updated source collected'.split())
        for name in ('dataflows.csv', 'BOJ-series.csv'):
            with io.TextIOWrapper(z.open(name), encoding='utf-8-sig') as f:
                rows = csv.reader(f)
                next(rows)
                for row in rows:
                    if name == 'dataflows.csv':
                        org, agency, code, version, label, url = row
                        check(url == catalog.FLOW[org])
                        w.writerow([org, agency, '통계표', code, version, label, '', '', '', '', '', url, meta['created']])
                    else:
                        agency, code, label, unit, freq, start, end, updated, url = row
                        check(url == catalog.BOJ + agency)
                        w.writerow(['BOJ', agency, '계열', code, '', label, unit, freq, start, end, updated, url, meta['created']])
    path = folder / 'catalog.parquet'
    db.execute("""COPY (SELECT * FROM read_csv(?, header=true, all_varchar=true)
                 ORDER BY portal,agency,code,edition) TO ? (FORMAT PARQUET, COMPRESSION ZSTD)""",
               [str(normalized), str(path)])
    counts = db.execute("""SELECT CASE WHEN portal='BOJ' THEN 'BOJ.'||agency ELSE portal END,
                           count(*) FROM read_parquet(?) GROUP BY 1""", [str(path)]).fetchall()
    check(dict(counts) == expected)
    check(not db.execute("""SELECT 1 FROM read_parquet(?) GROUP BY portal,agency,code,edition
                            HAVING count(*)>1 OR code IS NULL OR agency IS NULL LIMIT 1""",
                         [str(path)]).fetchone())
    return created.strftime('%Y%m%d%H%M%S%f') + '-' + digest(path.read_bytes()) + '.parquet', path


def search(db, path, terms, output):
    sql = 'SELECT * FROM read_parquet(?) WHERE ' + ' AND '.join(
        "contains(lower(concat_ws(' ',portal,agency,code,title,unit,freq)),lower(?))" for _ in terms)
    result = db.execute(sql + ' ORDER BY portal,agency,code,edition', [str(path), *terms])
    with output.open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(HEADER)
        while batch := result.fetchmany(2000):
            writer.writerows(map(catalog.safe, batch))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--publish', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('terms', nargs='*')
    args = parser.parse_args()
    check(bool(args.output) == bool(args.terms) and (args.publish or args.output))
    with tempfile.TemporaryDirectory() as tmp, columns.connect() as db:
        folder = Path(tmp)
        if args.publish:
            name, path = build(db, args.publish, folder)
            rclone('mkdir', REMOTE)
            rclone('copyto', str(path), REMOTE + '/' + name, '--immutable')
        else:
            name = max(n for n in rclone('lsf', REMOTE, '--files-only').splitlines() if re.fullmatch(PATTERN, n))
        restored = folder / 'verified.parquet'
        rclone('copyto', REMOTE + '/' + name, str(restored))
        check(digest(restored.read_bytes()) == name[21:-8])
        if args.output:
            search(db, restored, args.terms, args.output)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        raise SystemExit('Catalog operation failed: ' + type(error).__name__) from None
