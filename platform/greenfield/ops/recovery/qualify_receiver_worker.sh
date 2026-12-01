#!/usr/bin/env bash
# Called inside the isolated receiving account, before starting Office.
set -euo pipefail
# Podman must not read the enclosing receiver program from bash -s on stdin.
exec </dev/null
archive=$1; expected=$2; worker=$3; operator=$4; output=$5
# The same account and local store are used by the service after its private HOME is selected.
mkdir -p "$HOME/.config/containers"
cat > "$HOME/.config/containers/containers.conf" <<'CONF'
[engine]
cgroup_manager="cgroupfs"
events_logger="file"
CONF
python3 -B "$operator" install "$archive" --expect "$expected" > "$output/oci-image.json"

pin=$(jq -er .imageId "$output/oci-image.json")
# The production worker profile includes the immutable bytes of worker.py.
# Exercise that entry directly under the same account used by the capture helper.
account_home=$(getent passwd "$(id -u)" | cut -d: -f6)
[[ "$account_home" == "$HOME" ]]
bind_worker() { HOME="$account_home" python3 -I "$worker" "$@"; }
container=$(bind_worker start receiver-install 1 "$pin")
[[ "$container" =~ ^[a-f0-9]{64}$ ]]
trap 'bind_worker retire "$container" receiver-install 1' EXIT
bind_worker exec "$container" receiver-install 1 -- /usr/local/bin/node -e '
const fs=require("node:fs"),p=require("node:path"),cp=require("node:child_process");
const stack=["/ms-playwright"]; let chrome;
while(stack.length&&!chrome){const d=stack.pop();for(const e of fs.readdirSync(d,{withFileTypes:true})){const f=p.join(d,e.name);if(e.isDirectory())stack.push(f);else if(e.isFile()&&["chrome","headless_shell","chrome-headless-shell"].includes(e.name)){chrome=f;break;}}}
const dom=cp.execFileSync(chrome,["--no-sandbox","--disable-gpu","--headless","--disable-dev-shm-usage","--user-data-dir=/tmp/kit-prof","--dump-dom","data:text/html,<p>sobol-delivered</p>"],{encoding:"utf8",timeout:45000});
if(!dom.includes("sobol-delivered"))throw Error("restored Chromium DOM unavailable"); console.log(process.version);
' > "$output/browser.txt"
bind_worker retire "$container" receiver-install 1
trap - EXIT
# The installed launcher shares this receiving account with the rootless worker.
[[ -d "$XDG_RUNTIME_DIR" && ! -L "$XDG_RUNTIME_DIR" && -O "$XDG_RUNTIME_DIR" ]]
chmod 700 -- "$XDG_RUNTIME_DIR"
python3 - "$output" <<'REPORT'
import json, os, pathlib, sys
out = pathlib.Path(sys.argv[1])
info = json.loads((out / "oci-image.json").read_bytes())
assert info["scope"] == "receiving-account-rootless-store"
node = (out / "browser.txt").read_text().strip()
assert node.startswith("v") and node[1].isdigit()
info.update({"receiverUid": os.getuid(), "accountDefaultStoreVerified": True, "workerStarted": True,
             "workerRetired": True, "networkInterfaces": sorted(os.listdir("/sys/class/net")),
             "independentRootlessChromiumDom": True, "workerNode": node})
assert info["receiverUid"] and info["networkInterfaces"] == ["lo"]
(out / "oci.json").write_text(json.dumps(info, sort_keys=True) + "\n")
REPORT
