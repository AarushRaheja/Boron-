# Source this. `again <command ...>` runs it until it works, six times at most (TRIES), with a longer wait each time: one broken download must not end a run of hours.
export UV_EXCLUDE_NEWER=${UV_EXCLUDE_NEWER:-2026-12-31T18:00:00Z}  # the versions that are known to fit together, whatever comes out later
again() {
  local n wait=${AGAIN_WAIT:-5} tries=${TRIES:-6}
  for n in $(seq "$tries"); do
    "$@" && return 0
    echo "try $n of $tries did not work: $*" | cut -c1-200 >&2
    [ "$n" = "$tries" ] || sleep "$wait"; wait=$((wait * 2 > 60 ? 60 : wait * 2))
  done
  return 1
}
fetch() { curl -fsSL --connect-timeout 20 --speed-limit 1000 --speed-time 60 -o "$2" "$1" && [ -s "$2" ]; }  # <url> <file>, gives up when nothing arrives for a minute
packages() { apt-get update -qq && timeout 15m apt-get install -y -qq "$@" > /dev/null; }
