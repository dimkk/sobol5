"""Independent observations of the disposable rootless worker in the native smoke test."""
import contextlib
import hashlib
import json
from pathlib import Path
import subprocess
import selectors
import sys

WORKER_DIR = Path(__file__).resolve().parent.parent / "worker"
sys.path.insert(0, str(WORKER_DIR))
import worker

APP = "export function answer() { return 6 * 7; }\n"
BROWSER_URL = "http://127.0.0.1:41073/"
PAGE = """import {createServer} from 'node:http';
import {existsSync} from 'node:fs';
const server = createServer(async (_, res) => {
  if (!existsSync('./dist/answer.mjs')) { res.writeHead(503); res.end('pending'); return; }
  const {answer} = await import('./dist/answer.mjs');
  res.writeHead(200, {'content-type':'text/html'});
  res.end('<body style="background:#183b48;color:white;font:32px sans-serif"><h1>Sobol native build</h1>' +
          '<p>Observed answer: ' + answer() + '</p></body>');
});
server.listen(41073,'127.0.0.1',() => console.log('READY'));
"""
BUILD = """import {mkdirSync, readFileSync, writeFileSync} from 'node:fs';
mkdirSync('dist', {recursive:true});
writeFileSync('dist/answer.mjs', readFileSync('source.mjs'));
console.log('SOBOL_BUILD_OK');
"""


def cli(*args, stdin=None, timeout=70):
    result = subprocess.run(["/usr/bin/python3", "-I", str(WORKER_DIR / "worker.py"), *args],
                            env=worker.engine_env(), input=stdin, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        # Controller is invoked with a fixed action, an empty credential environment, and fixture-only arguments.
        problem = result.stderr.strip()[:360] if args[0] in {"start", "prepare", "retire"} else "observation failed"
        raise ValueError(f"worker {args[0]} failed ({result.returncode}): {problem}")
    return result.stdout.strip()


@contextlib.contextmanager
def isolated(order):
    image = cli("prepare", timeout=500)
    worker_id = cli("start", order, "1", image)
    binding = (worker_id, order, "1")
    try:
        yield binding
    finally:
        cli("retire", *binding)
        name, labels = worker.binding(order, "1")
        for suffix in ("-work", "-state"):
            volume = name + suffix
            if not worker.labels_match(worker.inspect("volume", volume).get("Labels") or {}, labels):
                raise ValueError("worker fixture volume ownership changed")
            worker.engine("volume", "rm", volume)


@contextlib.contextmanager
def retained(order, browser=False):
    with isolated(order) as binding:
        # Copy only fixture sources. No host directory is mounted into the work volume.
        for name, data in (("source.mjs", APP), ("build.mjs", BUILD)):
            cli("exec", *binding, "--", "sh", "-c", 'cat > "$1"', "stage", name, stdin=data)
        if browser:
            cli("exec", *binding, "--", "sh", "-c", 'cat > page.mjs', stdin=PAGE)
            cmd = ["/usr/bin/python3", "-I", str(WORKER_DIR / "worker.py"), "exec", *binding, "--", "node", "page.mjs"]
            app = subprocess.Popen(cmd, env=worker.engine_env(), stdout=subprocess.PIPE, text=True)
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(app.stdout, selectors.EVENT_READ)
                    if not selector.select(30) or app.stdout.readline().strip() != "READY":
                        raise ValueError("observation fixture did not listen in the retained worker")
                yield binding
            finally:
                app.terminate()
                try:
                    app.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    app.kill()
                    app.wait()
        else:
            yield binding


def entry(control, audit):
    # Only this trusted host shim has the rootless engine identity. T3 and OpenCode keep a private HOME.
    path = control / "worker-entry.py"
    cfg = control / "witness.json"
    sys.path.insert(0,str(WORKER_DIR.parent/"ops"/"organization"))
    from controller import prepare
    private = control/"native-worker-entry"
    private.mkdir(mode=0o700)
    entry = prepare(private/"worker.py")
    cfg.write_text(json.dumps({"env": {"PATH":"/usr/bin:/bin","HOME":str(control/"isolated-provider-home")}, "worker": str(entry),
                               "audit": str(audit), "images": str(control / "mcp-sha256")}))
    witness = Path(__file__).resolve().with_name("mcp_witness.py")
    path.write_text("import os,sys\n" + "os.execv('/usr/bin/python3', ['/usr/bin/python3','-I',"
                    + repr(str(witness)) + ", " + repr(str(cfg)) + ", *sys.argv[1:]])\n")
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
