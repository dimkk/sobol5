#!/usr/bin/env bash
# Exercise the exact namespace launcher and its exit status on a Linux receiver.
set -euo pipefail
wrapper=${1:-"$(dirname "$0")/../receiver_namespace.sh"}
wrapper=$(realpath -e "$wrapper")
area=$(mktemp -d /tmp/s5-receiver-script-XXXXXXXX)
user="sobol-recv-${area##*-}"
user=${user,,}
created=0
cleanup() {
  if (( created )); then sudo userdel "$user"; fi
  sudo rm -rf -- "$area"
}
trap cleanup EXIT

# Keep the rest of the script unavailable until Bash has started the reader.
# On the old bash -s path, the reader consumes the remaining command verbatim.
legacy_tail='printf legacy-completion > "$1/end"'
{
  printf '%s\n' 'touch "$1/ready"; cat > "$1/consumed"'
  for _ in {1..100}; do [[ ! -e "$area/ready" ]] || break; sleep .05; done
  [[ -e "$area/ready" ]]
  printf '%s\n' "$legacy_tail"
} | /bin/bash -euo pipefail -s -- "$area"
[[ ! -e "$area/end" && "$(cat "$area/consumed")" == "$legacy_tail" ]]

sudo useradd --no-create-home --home-dir "$area/home" --user-group "$user"
created=1
chmod 711 "$area"
sudo install -d -m 700 -o "$user" -g "$user" "$area/home" "$area/run"
literal='literal * $HOME and spaces'
SOBOL_RECEIVER_NO_NEW_PRIVILEGES=1 bash "$wrapper" "$area" "$user" "$literal" '' "$user" <<'RECEIVER'
[[ $# == 3 && $1 == 'literal * $HOME and spaces' && -z $2 && $(id -un) == "$3" ]]
[[ $(id -u) != 0 && $(ls /sys/class/net) == lo ]]
[[ $(awk '/^NoNewPrivs:/ {print $2}' /proc/self/status) == 1 ]]
[[ -f $0 && ! -L $0 && ! -w $0 && $(stat -c '%u:%g:%a' "$0") == "0:$(id -g):440" ]]
[[ $(readlink "/proc/$$/fd/0") == /dev/null ]]
cat > "$HOME/child-input"
[[ ! -s "$HOME/child-input" ]]
printf '%s\n' completed-after-child > "$HOME/end"
RECEIVER
[[ "$(sudo cat "$area/home/end")" == completed-after-child ]]
! compgen -G "$area/receiver-commands.*" > /dev/null || exit 1

rc=0
SOBOL_RECEIVER_NO_NEW_PRIVILEGES=1 bash "$wrapper" "$area" "$user" <<'RECEIVER' || rc=$?
bash -c 'exit 23'
printf '%s\n' unexpected > "$HOME/after-failure"
RECEIVER
[[ $rc == 23 ]]
if sudo test -e "$area/home/after-failure"; then exit 1; fi
! compgen -G "$area/receiver-commands.*" > /dev/null || exit 1
printf '%s\n' 'Verified legacy stdin loss, isolated staged program, literal arguments, completion, cleanup and child exit 23.'
