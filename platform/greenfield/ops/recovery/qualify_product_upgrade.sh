#!/usr/bin/env bash
set -euo pipefail
[[ $# == 4 ]]
candidate=$(realpath "$1")
expected=$2
expected_generation=$3
receipt=$(realpath -m "$4")
test -f "$candidate"
tools=$(cd "$(dirname "$0")" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
prior_tag=engineering-offline-46420133150-f0730436a504
prior_sha=70da0e38f5058ab86d3ac3c45d2d27c4e0ba851b5d5d088519538a80a23aa7e8
prior_qa=5f2d57530a8883af3ea5784d6bf1c876ea364a5eae608440ec9d9e6d87b535af
gh release download "$prior_tag" --repo dimkk/sobol5 --dir "$scratch" --pattern sobol-engineering-linux-x64.tar.gz --pattern offline-receiver.json
echo "$prior_qa  $scratch/offline-receiver.json" | sha256sum -c -
prior_gen=$(jq -er '.runtime.generation' "$scratch/offline-receiver.json")
python3 -I "$tools/offline_bundle.py" extract "$scratch/sobol-engineering-linux-x64.tar.gz" "$prior_sha" "$scratch/prior"
python3 -I "$tools/offline_bundle.py" extract "$candidate" "$expected" "$scratch/candidate"
[[ $(jq -er .generation "$scratch/prior/kit.json") == "$prior_gen" ]]
[[ $(jq -er .generation "$scratch/candidate/kit.json") == "$expected_generation" ]]
user=$(id -un)
sudo unshare --net -- bash -euc 'ip link set lo up; exec runuser -u "$1" -- env -i HOME="$2" LANG=C.UTF-8 PATH=/usr/bin:/bin python3 -B "$3/product_upgrade_drill.py" "$2/prior/generation" "$4" "$2/candidate/generation" "$5" --receipt "$6"' _ "$user" "$scratch" "$tools" "$prior_gen" "$expected_generation" "$receipt"
