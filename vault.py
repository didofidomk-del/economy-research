"""Compact production format. One baseline plus at most one cumulative patch."""
from datetime import UTC,datetime
import hashlib
import json
from pathlib import Path
import shutil
import struct
import tempfile
import uuid
import zipfile

import columns
import snapshot

MARK="compact.json"
PACK="recovery.zip"
DB="fx.sqlite3"
PAGE=4096
LIMIT=14
FILES=columns.FILES+(PACK,)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def changes(before,after,stream):
    with before.open("rb") as a,after.open("rb") as b:
        n=0
        while chunk:=b.read(PAGE):
            if chunk!=a.read(PAGE):
                stream.write(struct.pack(">Q",n)+chunk)
            n+=1


def apply(before,target,stream,length):
    if length<=0 or length%PAGE:
        raise ValueError("Unexpected database size")
    shutil.copyfile(before,target)
    with target.open("r+b") as out:
        out.truncate(length)
        prev=-1
        while head:=stream.read(8):
            n,=struct.unpack(">Q",head)
            page=stream.read(PAGE)
            if n<=prev or n*PAGE>=length or len(page)!=PAGE:
                raise ValueError("Bad delta page")
            out.seek(n*PAGE)
            out.write(page)
            prev=n


def pack(folder,out,version,base=None):
    digest=snapshot.verify(folder,False)
    if set(digest)!=set(snapshot.FILES+snapshot.desk.FILES):
        raise ValueError("Incomplete baseline")
    previous=None
    anchor=folder/".anchor"/DB
    if base:
        previous=base["base"] or base["version"]
        if base["depth"]>=LIMIT-1 or not anchor.exists():
            previous=None
    out.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(out/PACK,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
        for name in sorted(digest):
            if name!=DB or not previous:
                z.write(folder/name,name)
            else:
                with z.open("pages","w",force_zip64=True) as f:
                    changes(anchor,folder/DB,f)
    rows=columns.build(folder/DB,out,anchor if previous else None)
    sizes={name:(out/name).stat().st_size for name in FILES}
    return dict(format=1,version=version,base=previous,depth=base["depth"]+1 if previous else 0,
                digest=digest,db_bytes=(folder/DB).stat().st_size,rows=rows,sizes=sizes,
                stored_bytes=sum(sizes.values()),hashes={name:sha(out/name) for name in FILES})


def validate(meta,version):
    if (meta["version"]!=version or not snapshot.VERSION.fullmatch(version) or meta["format"]!=1
            or set(meta["digest"])!=set(snapshot.FILES+snapshot.desk.FILES)
            or set(meta["hashes"])!=set(FILES) or not 0<=meta["depth"]<LIMIT
            or bool(meta["base"])!=bool(meta["depth"])):
        raise ValueError("Invalid compact manifest")
    if meta["base"] and (not snapshot.VERSION.fullmatch(meta["base"]) or meta["base"]>=version):
        raise ValueError("Invalid recovery reference")


def unpack(src,folder,meta,anchor=None):
    validate(meta,meta["version"])
    if sha(src/PACK)!=meta["hashes"][PACK] or bool(anchor)!=bool(meta["base"]):
        raise ValueError("Recovery input mismatch")
    folder.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(src/PACK) as z:
        for name,expected in meta["digest"].items():
            target=folder/name
            if name==DB and anchor:
                with z.open("pages") as f:
                    apply(anchor/DB,target,f,meta["db_bytes"])
            else:
                with z.open(name) as a,target.open("wb") as b:
                    shutil.copyfileobj(a,b)
            if sha(target)!=expected:
                raise ValueError("Recovery digest mismatch")
    if snapshot.verify(folder,False)!=meta["digest"]:
        raise ValueError("Invalid restore")
    (folder/"verified.json").write_text(json.dumps(meta["digest"]),encoding="utf8")


def metadata(remote,version):
    if not snapshot.VERSION.fullmatch(version):
        raise ValueError("Invalid version")
    result=json.loads(snapshot.rclone("cat",remote+"/"+version+"/"+MARK))
    validate(result,version)
    return result


def download(remote,meta,out,names):
    out.mkdir(parents=True,exist_ok=True)
    for name in names:
        path=out/name
        snapshot.rclone("copyto",remote+"/"+meta["version"]+"/"+name,str(path),"--ignore-times")
        if sha(path)!=meta["hashes"][name]:
            raise ValueError("Remote file mismatch")


def restore(remote,version,folder,analysis=False):
    meta=metadata(remote,version)
    anchor=folder/".anchor"
    layers=[]
    if meta["base"]:
        parent=metadata(remote,meta["base"])
        if parent["base"]:
            raise ValueError("Nested anchor")
        download(remote,parent,anchor,FILES if analysis else [PACK])
        unpack(anchor,anchor,parent)
        layers.append(anchor)
    stage=folder/".current"
    download(remote,meta,stage,FILES if analysis else [PACK])
    unpack(stage,folder,meta,anchor if meta["base"] else None)
    if not meta["base"]:
        anchor.mkdir(exist_ok=True)
        shutil.copyfile(folder/DB,anchor/DB)
    (folder/MARK).write_text(json.dumps(meta),encoding="utf8")
    if analysis:
        layers.append(stage)
        columns.audit(folder/DB,layers)
    return layers


def publish(remote,folder):
    version=datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")+"-"+uuid.uuid4().hex
    previous=json.loads((folder/MARK).read_bytes()) if (folder/MARK).exists() else None
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        stage=root/"build"
        meta=pack(folder,stage,version,previous)
        validate(meta,version)
        target=remote+"/"+version+"/"
        for name in FILES:
            snapshot.rclone("copyto",str(stage/name),target+name,"--immutable")
        copy=root/"copy"
        download(remote,meta,copy,FILES)
        layers=[]
        if meta["base"]:
            anchor=folder/".anchor"
            parent=metadata(remote,meta["base"])
            download(remote,parent,anchor,columns.FILES)
            layers.append(anchor)
        unpack(copy,root/"restored",meta,layers[0] if layers else None)
        columns.audit(root/"restored"/DB,layers+[copy])
        marker=stage/MARK
        marker.write_bytes(json.dumps(meta,sort_keys=True).encode())
        snapshot.rclone("copyto",str(marker),target+MARK,"--immutable")
        if metadata(remote,version)!=meta:
            raise ValueError("Manifest verification failed")
    return version


def query_remote(remote,version,org,code,first,last):
    """Download only the column layers into a disposable query directory."""
    meta=metadata(remote,version)
    with tempfile.TemporaryDirectory() as tmp:
        layers=[]
        if meta["base"]:
            anchor=metadata(remote,meta["base"])
            if anchor["base"]:
                raise ValueError("Nested anchor")
            layers.append(Path(tmp)/"base")
            download(remote,anchor,layers[-1],columns.FILES)
        layers.append(Path(tmp)/"current")
        download(remote,meta,layers[-1],columns.FILES)
        return columns.query(layers,org,code,first,last)
