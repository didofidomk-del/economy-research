"""Immutable Parquet analysis layers. Never load SQLite extensions."""
from contextlib import closing
import csv
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

FILES=("series.parquet","observations.parquet")
TYPES=dict(origin="VARCHAR",org="VARCHAR",code="VARCHAR",period="VARCHAR",revision="INTEGER",
           amount="DOUBLE",unit="VARCHAR",url="VARCHAR",released="VARCHAR",collected="VARCHAR",
           indicator="VARCHAR",yoy="DOUBLE",raw="VARCHAR",native="VARCHAR",path="VARCHAR",
           divisor="BIGINT",cycle="VARCHAR")
META="origin,org,code,unit,url,indicator,native,path,divisor,cycle"
FACT="period,revision,amount,released,collected,yoy,raw"
KEY="origin,org,code,period,revision"
FIELDS=",".join(TYPES)
SELECT={
    "economic":"org,code,period,revision,value,unit,url,released,collected,indicator,yoy,NULL,NULL,NULL,NULL,NULL",
    "ecos_archive":"""'ECOS',code,period,revision,CAST(raw AS REAL)/divisor,unit,url,released,collected,
        NULL,NULL,raw,native,path,divisor,cycle""",
    "asia":"""CASE WHEN series LIKE 'CN_%' THEN 'NBS' ELSE 'DGBAS' END,series,start,revision,
        value,unit,source,released_at,collected_at,NULL,NULL,NULL,NULL,NULL,NULL,NULL""",
}
for table in ("rates","indicators","macro"):
    day="start" if table=="macro" else "day"
    SELECT[table]=f"""CASE WHEN instr(series,'/') THEN 'ECOS' ELSE 'FRED' END,
        series,{day},revision,value,unit,source,released_at,collected_at,NULL,NULL,NULL,NULL,NULL,NULL,NULL"""


def connect():
    import duckdb
    return duckdb.connect(config={"autoinstall_known_extensions":"false",
                                  "autoload_known_extensions":"false","threads":"2"})


def digest(rows):
    h=hashlib.sha256()
    for row in rows:
        h.update(json.dumps(row,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()+b"\n")
    return h.hexdigest()


def source(db,delta=False):
    for table,columns in sorted(SELECT.items()):
        query=f"SELECT '{table}',{columns} FROM main.{table}"
        if delta:
            prior=f"SELECT '{table}',{columns} FROM prior.{table}"
            if db.execute(prior+" EXCEPT "+query+" LIMIT 1").fetchone():
                raise ValueError("Historical records changed without a new revision")
            query+=" EXCEPT "+prior
        yield from db.execute(query+" ORDER BY 2,3,4,5")


def mount(db,folders):
    parts=[]
    for i,folder in enumerate(folders):
        meta,facts=[folder/name for name in FILES]
        db.read_parquet(str(meta)).create_view(f"catalog{i}")
        db.read_parquet(str(facts)).create_view(f"facts{i}")
        parts.append(f"SELECT {FIELDS} FROM facts{i} JOIN catalog{i} USING(sid)")
    db.execute("CREATE VIEW observations AS "+" UNION ALL ".join(parts))
    db.execute("""CREATE VIEW latest AS SELECT * FROM observations
        QUALIFY row_number() OVER(PARTITION BY origin,org,code,period ORDER BY revision DESC)=1""")


def batches(cursor):
    while rows:=cursor.fetchmany(8192):
        yield from rows


def build(path,out,base=None):
    out.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as src, \
            tempfile.TemporaryDirectory(dir=out) as tmp, closing(connect()) as db:
        if base:
            src.execute("ATTACH DATABASE ? AS prior",(base.resolve().as_uri()+"?mode=ro",))
        text=Path(tmp)/"rows.csv"
        with text.open("w",encoding="utf8",newline="") as f:
            writer=csv.writer(f,lineterminator="\n")
            writer.writerow(TYPES)
            def emit():
                for row in source(src,base is not None):
                    if "\\N" in row:
                        raise ValueError("CSV null marker collision")
                    writer.writerow(["\\N" if x is None else x for x in row])
                    yield row
            original=digest(emit())
        db.execute(f"""CREATE TEMP TABLE staging AS SELECT dense_rank() OVER(ORDER BY {META}) AS sid,*
            FROM read_csv(?,header=true,auto_detect=false,columns={TYPES},nullstr='\\N',
            delim=',',quote='"',escape='"')""",[str(text)])
        for name,query in zip(FILES,[f"SELECT DISTINCT sid,{META} FROM staging ORDER BY sid",
                                     f"SELECT sid,{FACT} FROM staging ORDER BY sid,period,revision"]):
            db.execute(f"COPY ({query}) TO ? (FORMAT PARQUET,COMPRESSION ZSTD)",[str(out/name)])
        mount(db,[out])
        if digest(batches(db.execute(f"SELECT * FROM observations ORDER BY {KEY}")))!=original:
            raise ValueError("Column round trip mismatch")
        return db.execute("SELECT count(*) FROM observations").fetchone()[0]


def audit(path,folders):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as src, closing(connect()) as db:
        mount(db,folders)
        if digest(source(src))!=digest(batches(db.execute(f"SELECT * FROM observations ORDER BY {KEY}"))):
            raise ValueError("Reconstructed observations differ")
        return db.execute("SELECT count(*) FROM observations").fetchone()[0]


def query(folders,org,code,first,last):
    with closing(connect()) as db:
        mount(db,folders)
        return db.execute("""SELECT origin,period,amount,unit,revision,url FROM latest
            WHERE org=? AND code=? AND period BETWEEN ? AND ? ORDER BY origin,period""",
                          [org,code,first,last]).fetchall()
