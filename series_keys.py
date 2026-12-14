"""Build a series-key inventory for explicitly supported SDMX tables."""
import argparse
import csv
from datetime import UTC, datetime
import io
from pathlib import Path
import tempfile
import time
import zipfile

import international as intl
import provider_catalog as catalog


def endpoint(k):
    base = intl.url(k).rsplit('/', 1)[0] + '/'
    return base + ('?lastNObservations=1' if k == 'CLI' else 'all?detail=serieskeysonly')


def keys(k, body):
    org, flow, dims, selector, _ = intl.TABLES[k]
    if org == 'BIS':
        rows = (s.attrib for s in intl.xml(body).findall('.//{*}Series'))
    else:
        rows = csv.DictReader(io.StringIO(body.decode('utf-8-sig')))
    result = set()
    for row in rows:
        if org != 'BIS':
            agency, name, version = flow.split(',')
            intl.check(row['DATAFLOW'] == f'{agency}:{name}({version})')
        values = [row[d] for d in dims.split()]
        intl.check(all(v and '.' not in v for v in values))
        code = '.'.join(values)
        intl.check(code not in result)
        result.add(code)
    choices = [(d or intl.WILDCARDS[k]).split('+') for d in selector.split('.')]
    intl.check(all('.'.join(key) in result for key in intl.itertools.product(*choices)))
    return sorted(result)


def fetch(k):
    time.sleep(4)
    return intl.subprocess.run(['curl.exe' if intl.os.name == 'nt' else 'curl', '-q', '-fsSL',
        '--compressed', '--proto', '=https', '--proto-redir', '=https', '--max-time', '60',
        '--max-filesize', '30000000', '-H', 'Accept: text/csv', endpoint(k)],
        check=True, capture_output=True, timeout=70).stdout


def build(target, get=fetch):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for k, (org, flow, dims, *_) in intl.TABLES.items():
            codes = keys(k, get(k))
            stamp = datetime.now(UTC).isoformat()
            with (folder / (k + '.csv')).open('w', encoding='utf-8-sig', newline='') as f:
                w = csv.writer(f)
                w.writerow(['기관','통계표','계열 코드','차원 순서','출처','목록 생성 UTC'])
                for code in codes:
                    w.writerow(catalog.safe([org,flow,code,dims,endpoint(k),stamp]))
        with zipfile.ZipFile(target, 'x', compression=zipfile.ZIP_DEFLATED) as z:
            for path in sorted(folder.glob('*.csv')):
                z.write(path, path.name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    build(parser.parse_args().output)
