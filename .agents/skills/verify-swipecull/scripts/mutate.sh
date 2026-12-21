#!/usr/bin/env bash
# Proves a check can fail. Applies one named, single-occurrence mutation to a tracked
# app file, runs verify.sh for the feature it covers, expects that run to FAIL, then
# restores the file from git and confirms the tree is clean again.
#
# Usage: mutate.sh <mutation-name>
#        mutate.sh --list
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

# name | feature | file | literal text to replace | replacement
MUTATIONS=(
"swipe-inverts-decision|swipe-keep-discard|apps/home/views.py|defaults={'decision': decision},|defaults={'decision': 'keep' if decision == 'trash' else 'trash'},"
"undo-keeps-row|review-undo|apps/home/views.py|    last_decision.delete()|    pass"
"finalize-keeps-files|delete-commit|apps/home/views.py|        MediaFile.objects.filter(pk__in=deleted_file_ids).delete()|        pass"
)

if [ "${1:-}" = "--list" ]; then
  for m in "${MUTATIONS[@]}"; do IFS='|' read -r n f file _ _ <<< "$m"; echo "$n ($f) -> $file"; done
  exit 0
fi

name="${1:-}"
[ -n "$name" ] || die "usage: mutate.sh <mutation-name> | --list"

spec=""
for m in "${MUTATIONS[@]}"; do
  case "$m" in "$name|"*) spec="$m" ;; esac
done
[ -n "$spec" ] || die "unknown mutation '$name' (try --list)"

IFS='|' read -r _ feature rel old new <<< "$spec"
target="$REPO_ROOT/$rel"
[ -f "$target" ] || die "mutation target missing: $rel"

cd "$REPO_ROOT"
git diff --quiet -- "$rel" && git diff --cached --quiet -- "$rel" \
  || die "$rel has uncommitted changes; refusing to mutate it"

count="$("$PY" -c 'import sys; print(open(sys.argv[1], encoding="utf-8").read().count(sys.argv[2]))' "$target" "$old")"
[ "$count" = 1 ] || die "expected exactly one occurrence of the mutation target in $rel, found $count"

out="$EVIDENCE_BASE/mutations"
mkdir -p "$out"
restore() {
  git checkout -- "$rel"
  if git diff --quiet -- "$rel"; then
    echo "mutate: restored $rel (clean)"
  else
    echo "mutate: $rel still differs after restore; fix by hand" >&2
  fi
}
trap restore EXIT

"$PY" -c 'import sys
path, old, new = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(path, encoding="utf-8").read()
open(path, "w", encoding="utf-8").write(text.replace(old, new, 1))
' "$target" "$old" "$new"
git diff -- "$rel" > "$out/$name.diff" || true
echo "mutate: applied $name to $rel"

set +e
"$SCRIPTS_DIR/verify.sh" --feature "$feature" > "$out/$name.log" 2>&1
rc=$?
set -e
restore
trap - EXIT

if [ "$rc" -ne 0 ]; then
  echo "mutate: $name FAILED the $feature check as expected (exit $rc). Log: $out/$name.log"
  exit 0
fi
echo "mutate: $name did NOT fail the $feature check. The check is not proving anything." >&2
exit 1
