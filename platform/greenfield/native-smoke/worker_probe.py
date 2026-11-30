"""Independent observations of the disposable rootless worker in the native smoke test."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

WORKER_DIR = Path(__file__).resolve().parent.parent / "worker"
sys.path.insert(0, str(WORKER_DIR))
import worker

APP = "export function answer() { return 6 * 7; }\n"
BUILD = """import {mkdirSync, readFileSync, writeFileSync} from 'node:fs';
mkdirSync('dist', {recursive:true});
writeFileSync('dist/answer.mjs', readFileSync('source.mjs'));
console.log('SOBOL_BUILD_OK');
"""


def cli(*args, stdin=None, timeout=70):
    return subprocess.run(["/usr/bin/python3", "-I", str(WORKER_DIR / "worker.py"), *args],
                          env=worker.engine_env(), input=stdin, capture_output=True, text=True,
                          timeout=timeout, check=True).stdout.strip()


@contextlib.contextmanager
def retained(order):
    image = cli("prepare", timeout=500)
    worker_id = cli("start", order, "1", image)
    binding = (worker_id, order, "1")
    try:
        # Copy only fixture sources. No host directory is mounted into the work volume.
        for name, data in (("source.mjs", APP), ("build.mjs", BUILD)):
            cli("exec", *binding, "--", "sh", "-c", 'cat > "$1"', "stage", name, stdin=data)
        yield binding
    finally:
        cli("retire", *binding)
        name, labels = worker.binding(order, "1")
        for suffix in ("-work", "-state"):
            volume = name + suffix
            if not worker.labels_match(worker.inspect("volume", volume).get("Labels") or {}, labels):
                raise ValueError("worker fixture volume ownership changed")
            worker.engine("volume", "rm", volume)


def entry(control, audit):
    # Preserve the controller's rootless-engine identity while T3 and OpenCode use a fresh HOME.
    # Every invocation is recorded before the standard worker receives its original argv.
    path = control / "worker-entry.py"
    path.write_text(
        "import json, os, sys\n"
        + "with open(" + repr(str(audit)) + ", 'a') as out:\n"
        + "    out.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        + "os.execve('/usr/bin/python3', ['/usr/bin/python3','-I',"
        + repr(str(WORKER_DIR / "worker.py")) + ", *sys.argv[1:]], "
        + repr(worker.engine_env()) + ")\n")
    return path


def observe(binding, forbidden):
    # Run in a fresh process in the same worker, independently of its stdout during the turn.
    script = """
       import fs from 'node:fs'; import crypto from 'node:crypto';
       import {answer} from './dist/answer.mjs';
       const bytes=fs.readFileSync('./dist/answer.mjs');
       console.log(JSON.stringify({answer:answer(), sha256:crypto.hash('sha256', bytes),
         forbidden:fs.existsSync(process.argv[1])}));
    """
    value = json.loads(cli("exec", *binding, "--", "node", "--input-type=module", "-e", script, forbidden))
    expected = {"answer": 42, "sha256": hashlib.sha256(APP.encode()).hexdigest(), "forbidden": False}
    if value != expected:
        raise ValueError("independent worker artifact or forbidden-effect check failed")
    return {"workerId": binding[0], **value}
