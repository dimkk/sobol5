#!/usr/bin/env bash
# Record actual build inputs and output bytes on the Linux x86-64 release candidate host.
set -euo pipefail
if [[ $# != 2 ]]; then
  echo "usage: bash build-inventory.sh PREPARED_AND_BUILT_SOURCE NEW_OUTPUT_DIRECTORY" >&2
  exit 2
fi
source_root=$(realpath "$1")
output_dir=$(realpath -m "$2")
[[ "$(uname -sm)" == "Linux x86_64" ]]
[[ -f "$source_root/source-receipt.json" && -f "$source_root/t3/apps/server/dist/bin.mjs" ]]
[[ -x "$source_root/opencode/packages/cli/dist/cli-linux-x64/bin/opencode" ]]
case "$output_dir/" in "$source_root/"*) echo "choose an output directory outside the sources" >&2; exit 2;; esac
[[ ! -e "$output_dir" && ! -L "$output_dir" ]]
destination="$output_dir"
scratch=$(mktemp -d --tmpdir="$(dirname "$destination")" .sobol-inventory-XXXXXXXX)
trap 'rm -rf -- "$scratch"' EXIT
output_dir="$scratch/report"
mkdir "$output_dir"
archive="$scratch/syft.tar.gz"
curl --fail --silent --show-error --location --retry 2 \
  https://github.com/anchore/syft/releases/download/v1.26.1/syft_1.26.1_linux_amd64.tar.gz -o "$archive"
echo "4f3e84f9467080c876deb0fa968da54309c6d21fb8c00fd3a4e547eb9f006835  $archive" | sha256sum --check
tar -xzf "$archive" -C "$scratch" syft
export SYFT_CHECK_FOR_APP_UPDATE=false
cp "$source_root/source-receipt.json" "$output_dir/"
(
  cd "$source_root"
  find t3/apps/server/dist -type f -print0 | sort -z | xargs -0 sha256sum
  sha256sum opencode/packages/cli/dist/cli-linux-x64/bin/opencode opencode-native/cli-linux-x64/bin/opencode
) > "$output_dir/build-output.sha256"
# This inventory includes installed build dependencies. The worker's OS/browser
# filesystem is a separately pinned OCI image and is outside this directory scan.
"$scratch/syft" scan "dir:$source_root" --source-name sobol-build-inputs \
  --exclude '**/.git/**' --exclude '**/.cache/**' -o "cyclonedx-json=$output_dir/build-inputs.cdx.json"
python3 - "$output_dir/build-inputs.cdx.json" <<'PY'
import json, sys
with open(sys.argv[1]) as report:
    bom = json.load(report)
if bom.get("bomFormat") != "CycloneDX" or not bom.get("components"):
    raise SystemExit("Empty or invalid build input inventory")
print("CycloneDX components:", len(bom["components"]))
PY
mv -T --no-clobber "$output_dir" "$destination"
test ! -d "$output_dir"
