#!/usr/bin/env bash
set -euo pipefail
archive=$1
runtime_sha=$2
generation=$3
extractor_sha=$4
output=$5
mode=${6:-visual}
case "$mode" in visual|pressure|timestamp) ;; *) exit 2 ;; esac
for digest in "$runtime_sha" "$generation" "$extractor_sha"; do [[ "$digest" =~ ^[a-f0-9]{64}$ ]]; done
work=$(mktemp -d /tmp/sobol-browser-XXXXXXXX)
chmod 711 "$work"
user=sobol-browser
sudo useradd --no-create-home --home-dir "$work/home" --user-group "$user"
sudo install -d -m 700 -o "$user" -g "$user" "$work/home"
install -d -m 755 "$work/independent" "$work/independent/driver" "$output"
here=$(cd "$(dirname "$0")" && pwd)
install -m 444 "$here"/{office_profile_host.py,office_profile_cli.mjs,office_browser_profile.mjs,office_pressure.mjs,installed.py,native_mcp.py,office_mcp_scenario.py} "$work/independent/"
install -m 444 "$here/fixtures/organization.fixture.v1.json" "$work/independent/"
if [[ "$mode" == timestamp ]]; then
  install -d -m 755 "$work/independent/independent"
  install -m 444 "$here/mcp_receiver_owner.mjs" "$work/independent/"
  install -m 444 "$here"/independent/{installed_office_time.py,office_time.mjs} "$work/independent/independent/"
  install -m 444 "$(dirname "$archive")/delivery.json" "$work/delivery.json"
fi
install -m 444 "$here/../owner-ui/"{package.json,package-lock.json} "$work/independent/driver/"
npm ci --prefix "$work/independent/driver" --ignore-scripts --no-audit --no-fund
extractor=$(dirname "$archive")/extract_kit.py
echo "$extractor_sha  $extractor" | sha256sum --check --strict
install -m 444 "$extractor" "$work/extract.py"
mv "$archive" "$work/installed.tar.gz"
chmod 444 "$work/installed.tar.gz"
chrome=$(command -v google-chrome || command -v chromium)
retain() {
  if sudo test -d "$work/home/report"; then
    sudo cp -a -- "$work/home/report/." "$output/"
    sudo chown -R "$(id -u):$(id -g)" "$output"
  fi
}
trap retain EXIT
sudo unshare --mount --net -- bash -euc '
  mount --make-rprivate /
  ip link set lo up
  mount -t tmpfs -o size=1m tmpfs /home/runner
  work=$1
  cd "$work/home"
  exec setpriv --reuid="$2" --regid="$2" --init-groups --no-new-privs env -i HOME="$work/home" PATH=/usr/bin:/bin \
    /bin/bash -euc '\''
      work=$1
      python3 -I "$work/extract.py" extract "$work/installed.tar.gz" "$2" "$HOME/kit" >/dev/null
      if [[ "$5" == timestamp ]]; then
        exec python3 -B "$work/independent/independent/installed_office_time.py" \
          --kit "$HOME/kit" --archive "$work/installed.tar.gz" --runtime-sha256 "$2" --generation "$3" \
          --delivery "$work/delivery.json" --chromium "$4" --playwright-root "$work/independent/driver" --output "$HOME/report"
      fi
      exec python3 -B "$work/independent/office_profile_host.py" --kit "$HOME/kit" --archive "$work/installed.tar.gz" \
        --runtime-sha256 "$2" --generation "$3" --chromium "$4" --playwright-root "$work/independent/driver" \
        --output "$HOME/report" --nodes 500 --soak-minutes 120 --mode "$5"
    '\'' _ "$work" "$3" "$4" "$5" "$6"
' _ "$work" "$user" "$runtime_sha" "$generation" "$chrome" "$mode"
