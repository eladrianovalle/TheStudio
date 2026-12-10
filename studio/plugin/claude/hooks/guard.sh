#!/bin/sh
if [ "${STUDIO_FORGE_ROLE+x}" = x ]; then
  exit 0
fi

project=$STUDIO_HOOK_PROJECT
launcher="${CLAUDE_PLUGIN_ROOT}/bin/studio"
identity=

if [ -f "$project/.studio/VERSION" ]; then
  first_line=
  IFS= read -r first_line < "$project/.studio/VERSION" || true
  if printf '%s\n' "$first_line" | command -p grep -Eq '^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$'; then
    identity=$first_line
  fi
elif [ -f "$project/studio/run_phase.py" ] && command -p grep -q '"engine_api"' "$project/studio/studio.manifest.json" 2>/dev/null; then
  identity=source-checkout
fi

if [ -z "$identity" ]; then
  exit 0
fi

if [ ! -f "$launcher" ]; then
  echo "Studio guard (unavailable): the plugin launcher is missing; reinstall the studio plugin." >&2
  exit 2
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "Studio guard (unavailable): python3 not found." >&2
  exit 2
fi

python3 "$launcher" hook pre-tool-use
status=$?
if [ "$status" -ne 0 ]; then
  if [ "$status" -ne 2 ]; then
    echo "Studio guard (failed): see the error above." >&2
  fi
  exit 2
fi

git_directory=$(git -C "$project" rev-parse --absolute-git-dir 2>/dev/null) || exit 0
observation="$git_directory/studio-guard-observed"
temporary="$observation.tmp.$$"
if printf 'engine %s\ngit-dir %s\n' "$identity" "$git_directory" > "$temporary" 2>/dev/null; then
  mv -f "$temporary" "$observation" 2>/dev/null || rm -f "$temporary"
fi
exit 0
