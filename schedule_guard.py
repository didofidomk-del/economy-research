"""Skip duplicate scheduled collection only after validating the published packet."""
from datetime import datetime, UTC
import hashlib
import json

import edition
import snapshot


def complete(now,read):
    local=now.astimezone(snapshot.fx.KST)
    gate=json.loads(read("economy-status.txt"))
    if gate.get("status")!="ready" or gate.get("date")!=local.date().isoformat():
        return False
    version=gate["version"]
    if not snapshot.VERSION.fullmatch(version):
        return False
    collected=datetime.strptime(version[:20],"%Y%m%d%H%M%S%f").replace(tzinfo=UTC)
    if not local.replace(hour=7,minute=15,second=0,microsecond=0)<=collected<=now:
        return False
    raw=read("economy-latest.txt")
    if hashlib.sha256(raw).hexdigest()!=gate["sha256"]:
        return False
    packet=json.loads(raw)
    if packet["version"]!=version:
        return False
    edition.validate_latest(packet,local.date())
    if not packet.get("long_term") or len(packet.get("external",[]))!=5:
        return False
    if hashlib.sha256(read("economy-explorer.html")).hexdigest()!=packet["explorer_sha256"]:
        return False
    return gate==json.loads(read("economy-status.txt"))


def main():
    def read(name):
        return snapshot.rclone("cat","economy:editorial/"+name).encode()
    try:
        ready=complete(datetime.now(UTC),read)
    except (ValueError,KeyError,TypeError,IndexError,RuntimeError,TimeoutError):
        ready=False
    print("skip" if ready else "collect")


if __name__=="__main__":
    main()
