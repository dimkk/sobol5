"""Prepare the local OpenCode worker entry for an owner-managed rootless Podman installation."""
import argparse
import hashlib
import os
from pathlib import Path
import sys
import tempfile

from grant import protected

WORKER = Path(__file__).resolve().parents[2] / "worker" / "worker.py"
LOCK = WORKER.with_name("image.lock.json")


def prepare(path):
    path=Path(path)
    if not path.is_absolute():
        raise ValueError("an absolute owner-controlled entry path is required")
    protected(path.parent,directory=True)
    env={name:os.environ[name] for name in ("HOME","XDG_RUNTIME_DIR","DBUS_SESSION_BUS_ADDRESS") if name in os.environ}
    if not os.path.isabs(env.get("HOME","")):
        raise ValueError("rootless engine owner HOME required")
    env.update(PATH="/usr/local/bin:/usr/bin:/bin",LANG="C")
    # The OpenCode provider keeps its isolated HOME. This fixed entry only restores the
    # rootless controller environment, never the caller's model or T3 credentials.
    pins={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in (WORKER,LOCK)}
    source=f'''import hashlib, os, sys
from pathlib import Path
if len(sys.argv)<2 or sys.argv[1] not in ("exec","browser"):
    raise SystemExit("native worker entry requires an admitted action")
for path, digest in {pins!r}.items():
    if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=digest:
        raise SystemExit("worker controller release changed")
os.execve("/usr/bin/python3",["/usr/bin/python3","-I",{str(WORKER)!r},*sys.argv[1:]],{env!r})
'''.encode()
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(source)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name,path)
        except FileExistsError:
            if protected(path).read_bytes()!=source:
                raise ValueError("existing controller entry has a different release or owner environment")
    fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return path


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("entry",type=Path)
    print(prepare(p.parse_args().entry))
