"""Inspect kernel observations over each delimited model read. The metadata lives outside the candidate."""
import gzip
import hashlib
import json
import re
import sys
from pathlib import Path

trace, model, output = map(Path, sys.argv[1:])
data = json.loads(model.read_text())
marker = re.compile(r'\bwrite\(2(?:<[^>]*>)?, "SOBOL_TRACE (begin|end) ([a-zA-Z0-9-]+)\\n"')
action = re.compile(r'\b(connect|sendto|sendmsg|sendmmsg|execve|execveat)\(')
inet_write = re.compile(r'\b(write|writev|sendfile|splice|copy_file_range)\([^\n]*?<(?:TCP|TCPv6|UDP|UDPv6):')
windows = {}
kernel_transcript = []
active = None
git_local_read = re.compile(r'\bexecve\("[^"]*/git", \["git", "--git-dir", "/[^"]*/sobol-office-review-[^"/]+/objects\.git", "cat-file", "(?:-s|blob)", "[a-f0-9]{40}(?:[a-f0-9]{24})?"\]')
local_object_reads = 0
with trace.open() as stream:
    for line in stream:
        match = marker.search(line)
        if match:
            kernel_transcript.append(line.strip())
            phase, label = match.groups()
            if phase == "begin":
                assert active is None and label not in windows, (label, active)
                active = label
                windows[active] = []
            else:
                assert active == label, (active, label)
                active = None
        elif active is not None and (call := (action.search(line) or inet_write.search(line))):
            kernel_transcript.append(line.strip())
            if active != "positive" and git_local_read.search(line):
                local_object_reads += 1
            else:
                windows[active].append([call.group(1), line.strip()[:400]])
assert active is None
control = windows.pop("positive")
assert {row[0] for row in control} >= {"connect", "execve"}, control
assert any(row[0] in {"write","writev","sendto","sendmsg"} and "native-model-positive-control" in row[1] for row in control), control
assert len(windows) == data["count"] * 10, len(windows)
for label, actual in windows.items():
    assert actual == [], (label, actual)
transcript = output.with_suffix(".syscalls.gz")
with gzip.open(transcript, "wt") as handle:
    handle.write("\n".join(kernel_transcript)+"\n")
result = {"candidate": data["candidate"], "seed":data["seed"], "sequences":data["count"], "windows":len(windows),
          "instrument":"Linux strace -f -yy, kernel connect/send/exec and connected INET descriptor write families", "positiveControl":control,
          "networkOrUnapprovedExecCallsInReadWindows":0, "offlineGitBlobExecAttempts": local_object_reads,"filteredTranscriptSHA256":hashlib.file_digest(transcript.open("rb"),"sha256").hexdigest(),"rawTraceSHA256":hashlib.file_digest(trace.open("rb"),"sha256").hexdigest(),
          "observedWindows":sorted(windows)}
output.write_text(json.dumps(result,indent=2)+"\n")
print("Traced",len(windows),"read windows; positive control connected and executed.")
