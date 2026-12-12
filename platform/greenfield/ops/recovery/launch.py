"""Start the isolated engineering installation. Release generations use runtime_switch."""
import argparse
import fcntl
import json
import os
from pathlib import Path

from recovery import require, digest
from runtime_generation import fingerprints
from runtime_health import FEEDBACK_MODES, serve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("anchor")
    parser.add_argument("--port", type=int, default=3773)
    parser.add_argument("--feedback", choices=FEEDBACK_MODES, default="FLAG_ONLY",
                        help="режим обратной связи в Office, по умолчанию FLAG_ONLY")
    parser.add_argument("--bootstrap-fd", type=int)
    args = parser.parse_args()
    require(1 <= args.port <= 65535, "invalid port")
    runtime = Path(__file__).resolve().parents[1]
    state = runtime.parent / "state"
    os.environ["XDG_RUNTIME_DIR"] = str(state / "run")
    fd = os.open(state, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.exit(1, "Соболь 5 уже запущен. Откройте его в браузере или остановите первый процесс перед запуском.\n")
    os.set_inheritable(fd, True)
    manifest = runtime / "runtime.json"
    require(digest(manifest) == args.anchor, "wrong application manifest")
    record = json.loads(manifest.read_bytes())
    require(record["schema"] == "sobol.engineering-install/v1" and record["closure"] == fingerprints(runtime),
            "installed application changed")
    require(record["hermes"] == json.loads((state / "hermes/release.json").read_bytes()),
            "Hermes installation changed")
    print(f"Office http://127.0.0.1:{args.port}/office", flush=True)
    serve(runtime, state, args.port, bootstrap_fd=args.bootstrap_fd, open_browser=True, feedback=args.feedback,
          verifier_sha256=record.get("verifierSha256"))


if __name__ == "__main__":
    main()
