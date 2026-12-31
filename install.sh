#!/bin/sh
# Usage: sh install.sh /path/to/your/repo
set -eu
src="$(cd "$(dirname "$0")" && pwd)/files"
repo="$(cd "${1:?Usage: sh install.sh /path/to/your/repo}" && git rev-parse --show-toplevel)"
command -v python3 >/dev/null || { echo "python3 is required. On macOS: xcode-select --install" >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' || { echo "python3 3.8 or later is required" >&2; exit 1; }

clash=""
for f in $(cd "$src" && find . -type f | sed 's|^\./||'); do
  if [ -e "$repo/$f" ] && ! cmp -s "$src/$f" "$repo/$f"; then clash="$clash  $f\n"; fi
done
if [ -n "$clash" ]; then
  printf "Nothing was installed. These files already exist and differ:\n$clash" >&2
  echo "Merge them by hand or move them away, then run this again." >&2; exit 1
fi
old="$(git -C "$repo" config core.hooksPath || true)"
if [ -n "$old" ] && [ "$old" != ".githooks" ]; then
  echo "Nothing was installed. core.hooksPath is already '$old' (Husky or similar)." >&2; exit 1
fi
cp -R "$src/." "$repo/"
git -C "$repo" config core.hooksPath .githooks

out="$(printf '{"tool_name":"Write","cwd":"%s","tool_input":{"file_path":"src/main/java/A.java"}}' "$repo" \
  | CLAUDE_PROJECT_DIR="$repo" python3 "$repo/.claude/hooks/ownership_guard.py")"
case "$out" in *'"deny"'*) echo "Installed in $repo. The ownership guard works.";;
  *) echo "Installed, but the ownership guard did NOT block a test write." >&2; exit 1;; esac
[ -e "$repo/docs/PRD.md" ] || echo "Next: save the PRD as docs/PRD.md."
