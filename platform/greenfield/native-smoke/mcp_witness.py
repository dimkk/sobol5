"""Transparent stdio witness for exactly the real worker command selected by OpenCode."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

config_file, *action = sys.argv[1:]
config = json.loads(Path(config_file).read_text())
with open(config["audit"], "a") as log:
    log.write(json.dumps(action) + "\n")
cmd = ["/usr/bin/python3", "-I", config["worker"], *action]
if action[0] != "browser":
    os.execve(cmd[0], cmd, config["env"])

# MCP uses newline-framed JSON-RPC. Forward bytes unchanged and hash any returned PNG.
with subprocess.Popen(cmd, env=config["env"], stdout=subprocess.PIPE) as browser:
    for line in browser.stdout:
        frame = json.loads(line)
        result = frame.get("result")
        for item in result.get("content", []) if isinstance(result, dict) else []:
            if item.get("type") == "image" and item.get("mimeType") == "image/png":
                image = base64.b64decode(item["data"], validate=True)
                with open(config["images"], "a") as out:
                    out.write(hashlib.sha256(image).hexdigest() + "\n")
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
    sys.exit(browser.wait())
