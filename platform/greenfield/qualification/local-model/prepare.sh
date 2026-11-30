#!/usr/bin/env bash
# Prepare the public CPU inference runtime and official open weights in a private directory.
set -euo pipefail
umask 077
[[ $# == 1 ]] || { echo "Usage: bash prepare.sh NEW_ASSET_DIRECTORY" >&2; exit 2; }
mkdir -m 700 -- "$1"
cd -- "$1"
base=https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/resolve/52d6c8ffea26cc873ac5ad116f8631268d7eb503
fetch() {
  local url=$1 file=$2 sha=$3
  curl --fail --location --silent --show-error --retry 2 --max-time 600 "$url" --output "$file.part"
  echo "$sha  $file.part" | sha256sum --check --status
  mv -- "$file.part" "$file"
}
fetch "$base/Qwen3VL-2B-Instruct-Q4_K_M.gguf" Qwen3VL-2B-Instruct-Q4_K_M.gguf 089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae
fetch "$base/mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf" mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82
fetch https://github.com/ggml-org/llama.cpp/releases/download/b12858/llama-b12858-bin-ubuntu-x64.tar.gz llama.tar.gz ad3157ecc1cc5be078d3b3928b425bd57dfea1b180e5788cc11bf3571aa9ece6
mkdir runtime
tar -xzf llama.tar.gz -C runtime --strip-components=1
./runtime/llama-server --version
