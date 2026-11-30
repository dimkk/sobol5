#!/usr/bin/env bash
# Prepare the public CPU inference runtime and official open weights in a private directory.
set -euo pipefail
umask 077
[[ $# == 1 || $# == 2 ]] || { echo "Usage: bash prepare.sh NEW_ASSET_DIRECTORY [PINNED_MODEL]" >&2; exit 2; }
profile=${2:-qwen3-vl-2b-instruct-q4km}
catalog=$(cd "$(dirname "$0")" && pwd)/models.json
settings=$(python3 - "$catalog" "$profile" <<'PYMODEL'
import json,sys
m=json.load(open(sys.argv[1]))[sys.argv[2]]
for k in ("repository","revision","weights","weightsSha256","projection","projectionSha256"):
    print(m[k])
PYMODEL
)
mapfile -t pinned <<< "$settings"
mkdir -m 700 -- "$1"
cd -- "$1"
base="https://huggingface.co/${pinned[0]}/resolve/${pinned[1]}"
fetch() {
  local url=$1 file=$2 sha=$3
  curl --fail --location --silent --show-error --retry 2 --max-time 600 "$url" --output "$file.part"
  echo "$sha  $file.part" | sha256sum --check --status
  mv -- "$file.part" "$file"
}
fetch "$base/${pinned[2]}" "${pinned[2]}" "${pinned[3]}"
fetch "$base/${pinned[4]}" "${pinned[4]}" "${pinned[5]}"
fetch https://github.com/ggml-org/llama.cpp/releases/download/b12858/llama-b12858-bin-ubuntu-x64.tar.gz llama.tar.gz ad3157ecc1cc5be078d3b3928b425bd57dfea1b180e5788cc11bf3571aa9ece6
mkdir runtime
tar -xzf llama.tar.gz -C runtime --strip-components=1
./runtime/llama-server --version
