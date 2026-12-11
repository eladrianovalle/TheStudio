#!/bin/sh
if [ "${STUDIO_FORGE_ROLE+x}" = x ]; then
  exit 0
fi

project=$STUDIO_HOOK_PROJECT
launcher="${CLAUDE_PLUGIN_ROOT}/bin/motora"
pin="$project/.studio/VERSION"
identity=source-checkout
legacy=

if [ -f "$pin" ]; then
  identity=
  { IFS= read -r identity < "$pin"; } 2>/dev/null || true
  case $identity in
    "{"*) legacy=yes ;;
  esac
fi

cache=${STUDIO_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/studio}
python=
{ IFS= read -r python < "$cache/hook-python"; } 2>/dev/null
if [ ! -x "$python" ]; then
  python=python3
fi

unavailable=
if [ ! -f "$launcher" ]; then
  unavailable="the plugin launcher is missing; reinstall the motora plugin."
elif ! command -v "$python" >/dev/null 2>&1; then
  unavailable="python3 not found."
fi

if [ -n "$unavailable" ]; then
  if [ -n "$legacy" ]; then
    exit 0
  fi
  echo "Studio guard (unavailable): $unavailable" >&2
  exit 2
fi

"$python" "$launcher" hook pre-tool-use
status=$?
if [ "$status" -ne 0 ]; then
  if [ "$status" -ne 2 ]; then
    echo "Studio guard (failed): see the error above." >&2
  fi
  exit 2
fi

if [ -n "$legacy" ]; then
  exit 0
fi

git_directory=$(git -C "$project" rev-parse --absolute-git-dir 2>/dev/null) || exit 0
observation="$git_directory/studio-guard-observed"

already_observed() {
  IFS= read -r engine_line && IFS= read -r directory_line || return 1
  IFS= read -r extra_line && return 1
  [ -z "$extra_line" ] && [ "$engine_line" = "engine $identity" ] && [ "$directory_line" = "git-dir $git_directory" ]
}

if { already_observed < "$observation"; } 2>/dev/null; then
  exit 0
fi

temporary="$observation.tmp.$$"
if printf 'engine %s\ngit-dir %s\n' "$identity" "$git_directory" > "$temporary" 2>/dev/null; then
  mv -f "$temporary" "$observation" 2>/dev/null || rm -f "$temporary"
fi
exit 0
