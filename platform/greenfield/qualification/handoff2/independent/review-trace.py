"""Inspect kernel observations over each delimited model read. The metadata lives outside the candidate."""
import hashlib
import json
import re
import sys
from pathlib import Path

trace, model, output = map(Path, sys.argv[1:])
data = json.loads(model.read_text())
marker = re.compile(r'\bwrite\(2, "SOBOL_TRACE (begin|end) ([a-zA-Z0-9-]+)\\n"')
action = re.compile(r'\b(connect|sendto|sendmsg|sendmmsg|execve|execveat)\(')
windows = {}
active = None
with trace.open() as stream:
    for line in stream:
        match = marker.search(line)
        if match:
            phase, label = match.groups()
            if phase == "begin":
                assert active is None and label not in windows, (label, active)
                active = label
                windows[active] = []
            else:
                assert active == label, (active, label)
                active = None
        elif active is not None and (call := action.search(line)):
            windows[active].append([call.group(1), line.strip()[:400]])
assert active is None
control = windows.pop("positive")
assert {row[0] for row in control} >= {"connect", "execve"}, control
assert len(windows) == data["count"] * 8, len(windows)
for label, actual in windows.items():
    assert actual == [], (label, actual)
result = {"candidate": data["candidate"], "seed":data["seed"], "sequences":data["count"], "windows":len(windows),
          "instrument":"Linux strace -f, kernel connect/send/exec syscall families", "positiveControl":control,
          "networkOrExecCallsInReadWindows":0,"rawTraceSHA256":hashlib.file_digest(trace.open("rb"),"sha256").hexdigest(),
          "observedWindows":sorted(windows)}
output.write_text(json.dumps(result,indent=2)+"\n")
print("Traced",len(windows),"read windows; positive control connected and executed.")
