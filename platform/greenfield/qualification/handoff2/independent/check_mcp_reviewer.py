#!/usr/bin/env python3
"""Check the reviewer on the preserved 374af native transcripts and one altered result per case."""
import argparse
import copy
import gzip
import json
from pathlib import Path
from review_mcp import MANDATE, evaluate, require, sha

ROOT = "317da9e9a013524285ccf7fb81c3685726cc8e5fad93401f64416abe4360db3f"


def check(folder):
    q = Path(__file__).resolve().parents[1]
    raw = (folder/"index.json").read_bytes()
    require(sha(raw)==ROOT,"different historical MCP observation")
    index = json.loads(raw)
    for case in MANDATE:
        data = (folder/(case+".json.gz")).read_bytes()
        require(sha(data)==index["cases"][case]["sha256"],"changed original raw journal")
        rows = json.loads(gzip.decompress(data))
        count=evaluate(case,rows,q)
        changed=copy.deepcopy(rows)
        if case=="MC-01":
            listing=next(r for r in changed if r["action"]=="mcp.tools/list")
            name=next(n for n in listing["response"] if n.startswith("sobol_"))
            listing["response"][name]["inputSchema"]={}
        elif case=="MC-04":
            next(r for r in changed if r["action"]=="mcp.unread-response-close")["response"]["operationId"]="different"
        elif case=="MC-05":
            next(r for r in changed if r["action"]=="receiver.read-only-sqlite")["rows"].pop()
        elif case=="MC-25":
            next(r for r in changed if r["action"]=="mcp.notifications/cancelled")["error"]={"message":"undelivered"}
        else:
            next(r for r in changed if r["action"]=="native.owner-rpc" and r["request"]["payload"]["operation"]=="resources.get")["response"]["value"]["data"]["groups"]=[{"funded":True}]
        try:
            evaluate(case,changed,q)
        except ValueError:
            print(case,count,"assertions; altered result refused")
        else:
            raise AssertionError(case+" failed to detect the altered result")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations",type=Path)
    check(parser.parse_args().observations)
