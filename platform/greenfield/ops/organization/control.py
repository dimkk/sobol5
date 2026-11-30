#!/usr/bin/env python3
"""Inspect and operate a Sobol organization through its authenticated local T3 service."""
import argparse
import http.client
import json
import sys

from portable import decode, native

SCOPED = ("view", "replay", "pause", "resume", "checkpoint")
WRITE = ("pause", "resume", "checkpoint", "put", "transfer", "fork")


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True, help="numeric loopback T3 origin")
    parser.add_argument("--token-fd", required=True, type=int, help="open file descriptor with the owner bearer")
    commands = parser.add_subparsers(dest="op", required=True)
    for op in ("init", *SCOPED, "fork", "compare", "transfer", "put"):
        sub = commands.add_parser(op)
        sub.add_argument("branch", help="destination branch" if op in ("fork", "transfer") else "branch")
        if op in SCOPED:
            sub.add_argument("--root", help="stable key of an order or matryoshka")
            sub.add_argument("--scope", choices=("self", "subtree"))
        if op in ("view", "replay", "compare"):
            sub.add_argument("--at", type=int, help="branch revision")
        if op in WRITE:
            sub.add_argument("--request", required=True, help="stable idempotency key for this operation")
        if op in ("pause", "resume", "checkpoint", "transfer", "put"):
            sub.add_argument("--expected", type=int, required=True, help="observed destination revision")
        if op == "fork":
            sub.add_argument("checkpoint", help="digest of a supported point")
        if op == "compare":
            sub.add_argument("other")
            sub.add_argument("--other-at", type=int, dest="otherAt")
        if op == "transfer":
            sub.add_argument("--from", required=True, help="source branch")
            sub.add_argument("--source-at", type=int, required=True, dest="sourceAt")
            sub.add_argument("--key", required=True, help="accepted artifact key")
            sub.add_argument("--decision", required=True, help="acceptance decision key")
        if op == "put":
            sub.description = "Read the JSON entity from standard input."
    args = parser.parse_args(argv)
    command = {key: val for key, val in vars(args).items() if key not in ("server", "token_fd") and val is not None}
    if command.get("scope") == "self" and not command.get("root"):
        parser.error("--scope self requires --root")
    if args.op == "put" and args.token_fd == 0:
        parser.error("use separate descriptors for the bearer and entity")
    args.database = None
    return parser, args, command


def main(argv=None):
    parser, args, command = parse(argv)
    try:
        if args.op == "put":
            data = sys.stdin.buffer.read(1024 * 1024 + 1)
            if len(data) > 1024 * 1024:
                raise ValueError("entity exceeds 1 MiB")
            command["entity"] = decode(data)
        result = native(args, command)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    except (OSError, ValueError, http.client.HTTPException) as exc:
        parser.exit(2, f"organization command failed: {exc}\n")


if __name__ == "__main__":
    main()
