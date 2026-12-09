#!/usr/bin/env bash
set -euo pipefail

root=${VINTAGE_STORY_PATH:?}
data="$root/data"
profile="$root/profile"
: "${password:?Missing password key in the Vintage Story join-password Secret}"

# The image regenerates from example_serverconfig.json. Prepare that input
# before handing startup, backups and shutdown back to its usual entrypoint.
previous=/dev/null
if [[ -f "$data/serverconfig.json" ]]; then
  previous="$data/serverconfig.json"
fi
template=$(mktemp "$root/.serverconfig-template.XXXXXX")
trap 'rm -f -- "$template"' EXIT
jq -e --slurpfile previous "$previous" --arg fresh_id "$(cat /proc/sys/kernel/random/uuid)" '
  ($previous[0] // {}) as $old
  | .Password = env.password
  | .ServerIdentifier = ($old.ServerIdentifier // $fresh_id)
  | .NextPlayerGroupUid = ($old.NextPlayerGroupUid // .NextPlayerGroupUid)
  | if $old.WorldConfig.SaveFileLocation == .WorldConfig.SaveFileLocation then
      .LastLaunchMods = $old.LastLaunchMods
      | .LastLaunchPlaystyle = $old.LastLaunchPlaystyle
    else . end
' "$profile/serverconfig.json" > "$template"
mv -f -- "$template" "$root/example_serverconfig.json"
# Its generator guesses types from env vars. Preserve numeric-looking or
# boolean-looking passwords as literal strings via the prepared template.
unset password

exec "$root/entrypoint.sh"
