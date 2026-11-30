#!/usr/bin/env python3
"""Retain and restore a consistent T3 SQLite image without activating a writer (Linux)."""
import argparse
import contextlib
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import time


SCHEMA = "sobol.retained-t3-database/v1"
FILES = {"statev2.sqlite", "candidate.lock.json", "recovery.py"}
HERE = Path(__file__).resolve()


def require(test, message):
    if not test:
        raise ValueError(message)


def canonical(data):
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()


def digest(path):
    require(stat.S_ISREG(path.lstat().st_mode), "expected a regular file")
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def flush(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(stage, dest):
    # Plain rename may overwrite an existing empty directory. Never replace a
    # destination, even when two operators publish the same snapshot at once.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    if rename(-100, os.fsencode(stage), -100, os.fsencode(dest), 1) != 0:
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            return
        raise OSError(code, os.strerror(code))
    flush(dest.parent)


def closed_database(path):
    uri = path.absolute().as_uri() + "?mode=ro&immutable=1"
    return contextlib.closing(sqlite3.connect(uri, uri=True))


def inspect_db(path):
    # immutable=1 is safe only on the standalone image produced by SQLite.backup.
    with closed_database(path) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite integrity check failed")
        require(db.execute("PRAGMA foreign_key_check").fetchone() is None, "foreign key violation")
        expected = {"orchestration_events", "sobol_bindings"}
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        require(expected <= tables, "expected a T3 database with Sobol bindings")
        return {
            "schema_version": db.execute("PRAGMA schema_version").fetchone()[0],
            "user_version": db.execute("PRAGMA user_version").fetchone()[0],
            "event_rows": db.execute("SELECT count(*) FROM orchestration_events").fetchone()[0],
            "binding_rows": db.execute("SELECT count(*) FROM sobol_bindings").fetchone()[0],
        }


def kit_record(directory, anchor):
    require(bool(re.fullmatch("[0-9a-f]{64}", anchor)), "invalid recovery anchor")
    require(not directory.is_symlink() and directory.is_dir(), "expected a recovery directory")
    require({p.name for p in directory.iterdir()} == FILES | {"manifest.json"}, "unexpected kit contents")
    manifest = directory / "manifest.json"
    require(digest(manifest) == anchor, "manifest does not match trusted digest")
    record = json.loads(manifest.read_bytes())
    require(record["schema"] == SCHEMA and set(record["files"]) == FILES, "unsupported kit")
    require(all(digest(directory / k) == v for k, v in record["files"].items()), "kit checksum mismatch")
    require(inspect_db(directory / "statev2.sqlite") == record["database"], "database summary mismatch")
    return record


def retain(source, lock, store):
    require(stat.S_ISREG(source.lstat().st_mode), "expected a regular T3 database")
    require(stat.S_ISREG(lock.lstat().st_mode), "expected a regular candidate lock")
    require(not store.is_symlink(), "invalid kit store")
    store.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=store, prefix=".retaining-") as temp:
        stage = Path(temp) / "kit"
        stage.mkdir(mode=0o700)
        image = stage / "statev2.sqlite"
        # The live source may use WAL. Do not use file copying or immutable=1
        # on the source: committed frames can live entirely in its WAL.
        uri = source.absolute().as_uri() + "?mode=ro"
        deadline = time.monotonic() + 120
        def check_progress(status, remaining, total):
            if time.monotonic() > deadline:
                raise TimeoutError("unable to capture a stable snapshot within 120 seconds")
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as src, contextlib.closing(sqlite3.connect(image)) as dst:
            src.backup(dst, pages=256, progress=check_progress, sleep=0.05)
            dst.execute("PRAGMA journal_mode=DELETE")
        shutil.copyfile(lock, stage / "candidate.lock.json")
        pin = json.loads((stage / "candidate.lock.json").read_bytes())
        require(pin["format"] == 1 and {"t3", "opencode"} <= pin["sources"].keys(), "unsupported candidate lock")
        shutil.copyfile(HERE, stage / "recovery.py")
        record = {"schema": SCHEMA, "files": {k: digest(stage / k) for k in FILES}, "database": inspect_db(image)}
        manifest = stage / "manifest.json"
        manifest.write_bytes(canonical(record))
        anchor = digest(manifest)
        for entry in stage.iterdir():
            entry.chmod(0o400)
            flush(entry)
        flush(stage)
        publish(stage, store / anchor)
        kit_record(store / anchor, anchor)
    return {"schema": SCHEMA, "anchor": anchor, "database": record["database"]}


def restore(kit, anchor, destination):
    record = kit_record(kit, anchor)
    dest = destination.absolute()
    require(dest.parent.is_dir(), "recovery parent directory must already exist")
    require(not dest.resolve().is_relative_to(kit.resolve()), "restoration inside a kit is unsupported")
    state = {"schema": "sobol.retained-t3-quarantine/v1", "anchor": anchor,
             "activation": "quarantined", "t3Started": False}
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".restoring-") as temp:
        stage = Path(temp) / "quarantine"
        stage.mkdir(mode=0o700)
        image = stage / "statev2.sqlite"
        shutil.copyfile(kit / "statev2.sqlite", image)
        require(digest(image) == record["files"]["statev2.sqlite"], "image changed during restore")
        require(inspect_db(image) == record["database"], "restored database mismatch")
        receipt = stage / "restore.json"
        receipt.write_bytes(canonical(state))
        for entry in (image, receipt):
            entry.chmod(0o400)
            flush(entry)
        flush(stage)
        publish(stage, dest)
    directory = dest.lstat()
    require(stat.S_ISDIR(directory.st_mode) and directory.st_uid == os.getuid()
            and stat.S_IMODE(directory.st_mode) == 0o700, "destination is not a private quarantine")
    require({p.name for p in dest.iterdir()} == {"restore.json", "statev2.sqlite"}, "destination conflict")
    for file in dest.iterdir():
        info = file.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == 0o400, "quarantine file permissions or ownership changed")
    require(digest(dest / "restore.json") == hashlib.sha256(canonical(state)).hexdigest()
            and digest(dest / "statev2.sqlite") == record["files"]["statev2.sqlite"], "destination conflict")
    return state


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    capture = sub.add_parser("retain", help="write a private, content-addressed database recovery kit")
    capture.add_argument("database", type=Path)
    capture.add_argument("candidate_lock", type=Path)
    capture.add_argument("store", type=Path)
    for action in ["verify", "restore"]:
        command = sub.add_parser(action)
        command.add_argument("kit", type=Path)
        command.add_argument("--expect", required=True, help="manifest SHA-256 from a trusted independent receipt")
        if action == "restore":
            command.add_argument("quarantine", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "retain":
            result = retain(args.database, args.candidate_lock, args.store)
        elif args.action == "verify":
            result = kit_record(args.kit, args.expect)
        else:
            result = restore(args.kit, args.expect, args.quarantine)
    except (AttributeError, KeyError, TypeError, ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f"Recovery stopped: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    cli()
