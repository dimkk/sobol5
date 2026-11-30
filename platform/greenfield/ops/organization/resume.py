"""Resume the verified physical worker of a previously sealed native order."""
import argparse
import json
from pathlib import Path

from portable import native, read_token
from seal import resume

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server",required=True)
    p.add_argument("--token-fd",type=int,required=True)
    p.add_argument("--git-dir",required=True,type=Path)
    p.add_argument("--attestations",required=True,type=Path)
    for field in ("branch","order","original_seal_request"):
        p.add_argument(field)
    p.add_argument("expected",type=int)
    a=p.parse_args()
    a.database=None
    token=read_token(a.token_fd)
    print(json.dumps(resume(lambda cmd:native(a,cmd,bearer=token),a.git_dir,a.attestations,
                            a.branch,a.order,a.original_seal_request,a.expected),sort_keys=True))
