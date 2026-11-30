#!/usr/bin/env python3
"""Race synthetic generation selections and terminate the selector at both commit boundaries."""
import argparse
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import sys


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def run(recovery):
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(recovery), str(recovery / "tests")]
    import runtime_switch as switch
    from test_runtime_switch import InstallUpdate

    fixture = InstallUpdate()
    ctx = multiprocessing.get_context("fork")
    workers = []
    try:
        fixture.setUp()
        a, b, _ = fixture.generations
        contenders = 10
        barrier = ctx.Barrier(contenders)

        def compete(index):
            choice = (a, b)[index % 2]
            barrier.wait(timeout=10)
            try:
                selected = switch.select(fixture.home, *choice, 0)
            except (ValueError, BlockingIOError):
                os._exit(2)
            os._exit(0 if selected["anchor"] == choice[1] else 1)

        for index in range(contenders):
            proc = ctx.Process(target=compete, args=(index,))
            proc.start()
            workers.append(proc)
        for proc in workers:
            proc.join(15)
            require(proc.exitcode in (0, 2), "unexpected contender outcome")
        winner = switch.status(fixture.home)
        epochs = fixture.home / "epochs"
        require(winner["epoch"] == 1 and len(list(epochs.iterdir())) == 1, "competing generation committed")
        for index, proc in enumerate(workers):
            if proc.exitcode == 0:
                require((a, b)[index % 2][1] == winner["anchor"], "acknowledged a different target")
        require(any(proc.exitcode == 0 for proc in workers), "no selector acknowledged the committed epoch")
        initial = 0 if winner["anchor"] == a[1] else 1
        other = (a, b)[1 - initial]

        service = fixture.start(initial, 1)
        database = fixture.home / "state/t3/userdata/statev2.sqlite"
        inode = database.stat().st_ino
        with sqlite3.connect(database) as conn:
            conn.execute("CREATE TABLE installed_user_data (payload TEXT)")
            conn.execute("INSERT INTO installed_user_data VALUES ('offline-control')")
        try:
            switch.select(fixture.home, *other, 1)
        except BlockingIOError:
            pass
        else:
            raise AssertionError("selected another generation while the service held the writer lock")
        fixture.stop(service)

        def interrupt(boundary):
            def fault(position):
                if boundary == position:
                    os._exit(9)
            switch.select(fixture.home, *other, 1, fault)

        for boundary, expected_epoch in (("before_switch", 1), ("after_switch", 2)):
            proc = ctx.Process(target=interrupt, args=(boundary,))
            proc.start()
            workers.append(proc)
            proc.join(12)
            require(proc.exitcode == 9, "fault did not terminate the selector process")
            require(switch.status(fixture.home)["epoch"] == expected_epoch, "unexpected committed epoch after interruption")
        ack = switch.select(fixture.home, *other, 1)
        require(ack == switch.status(fixture.home) and ack["epoch"] == 2, "lost acknowledgement duplicated the transition")
        require(len(list(epochs.iterdir())) == 2, "retry created another generation slot")

        fixture.stop(fixture.start(1 - initial, 2))
        require(database.stat().st_ino == inode, "generation switch replaced the SQLite file")
        with sqlite3.connect(database) as conn:
            require(conn.execute("SELECT payload FROM installed_user_data").fetchall() == [("offline-control",)],
                    "persistent user fact changed")
            require(conn.execute("SELECT COUNT(*) FROM facts").fetchone() == (2,), "unexpected number of service facts")
        return {"scope": "linux-synthetic-runtime-transition", "contenders": contenders,
                "epochs": [1, 2], "activeWriterFenced": True, "lostAckIdempotent": True,
                "retainedDatabaseInode": True, "retainedUserFacts": 1, "serviceStarts": 2}
    finally:
        for proc in workers:
            if proc.is_alive():
                proc.kill()
                proc.join(4)
        fixture.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    default = Path(__file__).resolve().parents[2] / "ops/recovery"
    parser.add_argument("--recovery-dir", type=Path, default=default)
    print(json.dumps(run(parser.parse_args().recovery_dir.resolve()), sort_keys=True))
