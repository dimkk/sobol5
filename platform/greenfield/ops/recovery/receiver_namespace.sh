#!/usr/bin/env bash
set -euo pipefail
work=$(realpath "$1"); user=$2; shift 2
[[ "$user" == sobol-cutover || "$user" =~ ^sobol-recv-[a-z0-9]+$ ]]
unit="$user.service"
program=
cleanup() {
  status=$?
  trap - EXIT INT TERM
  if sudo systemctl is-active --quiet "$unit"; then sudo systemctl stop "$unit"; fi
  if [[ -n "$program" ]]; then rm -f -- "$program"; fi
  # A failed receiver must also release all its child processes, pause processes
  # and delegated cgroups before its private home and account are disposed.
  cg="/sys/fs/cgroup/system.slice/$unit"
  for _ in {1..30}; do [[ -d "$cg" ]] || break; sleep 1; done
  [[ ! -d "$cg" ]] || { echo "Receiver cgroup still exists" >&2; exit 1; }
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
privilege_flags=()
if [[ ${SOBOL_RECEIVER_NO_NEW_PRIVILEGES:-0} == 1 ]]; then
  privilege_flags=(--property=NoNewPrivileges=yes)
fi
# Child processes may drain stdin. Stage the complete operator script in the
# runner-owned directory and give the receiving group read-only access.
program=$(mktemp "$work/receiver-commands.XXXXXXXX")
cat > "$program"
sudo chown "root:$user" "$program"
sudo chmod 0440 "$program"
# Give the new account its own delegated cgroup and network namespace. No user
# session bus is shared with the receiver; its Podman starts containers locally.
sudo systemd-run --quiet --pipe --wait --collect --service-type=exec --unit="$unit" \
  "${privilege_flags[@]}" --uid="$user" --gid="$user" --property=Delegate=yes --property=PrivateNetwork=yes \
  --property=KillMode=control-group --property=TimeoutStopSec=30s --property=RuntimeMaxSec=45min \
  --property=PrivateMounts=yes --property=InaccessiblePaths=/home/runner \
  --working-directory="$work/home" /usr/bin/env -i HOME="$work/home" XDG_RUNTIME_DIR="$work/run" \
  PATH=/usr/bin:/bin /bin/bash -euo pipefail -- "$program" "$@" </dev/null
