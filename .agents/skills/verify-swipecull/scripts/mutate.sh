#!/usr/bin/env bash
# Proves a check can fail. Applies one named, single-occurrence mutation to a tracked
# app file, runs verify.sh for the feature it covers, then restores the file from git
# and confirms the tree is clean again.
#
# A mutation is PROVEN only when the verify output shows the exact step it targets
# failing, and shows no infrastructure failure (see check_log below). Anything else
# that goes wrong is a harness ERROR, which is never reported as a success.
#
# Usage: mutate.sh <mutation-name> [--port N]   (--port is passed through to verify.sh)
#        mutate.sh --list
# Exit: 0 proven; 1 the check did not fail (not proving anything); 2 harness ERROR.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

# name | feature | file | literal text to replace | replacement | step that must FAIL
MUTATIONS=(
"swipe-inverts-decision|swipe-keep-discard|apps/home/views.py|defaults={'decision': decision},|defaults={'decision': 'keep' if decision == 'trash' else 'trash'},|Keep button records IMG_0001 as kept and moves to IMG_0002"
"undo-keeps-row|review-undo|apps/home/views.py|    last_decision.delete()|    pass|Undo button restores IMG_0002 and deletes its decision"
"finalize-keeps-files|delete-commit|apps/home/views.py|        MediaFile.objects.filter(pk__in=deleted_file_ids).delete()|        pass|confirm deletes the 2 discarded files and the toast says so"
)

if [ "${1:-}" = "--list" ]; then
  for m in "${MUTATIONS[@]}"; do
    IFS='|' read -r n f file _ _ step <<< "$m"
    echo "$n ($f) -> $file; must fail: \"$step\""
  done
  exit 0
fi

name="${1:-}"
[ -n "$name" ] || die "usage: mutate.sh <mutation-name> [--port N] | --list"
shift

port_args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --port) [ -n "${2:-}" ] || die "--port needs a value"; port_args=(--port "$2"); shift 2 ;;
    *) die "unknown argument: $1" ;;
  esac
done

spec=""
for m in "${MUTATIONS[@]}"; do
  case "$m" in "$name|"*) spec="$m" ;; esac
done
[ -n "$spec" ] || die "unknown mutation '$name' (try --list)"

IFS='|' read -r _ feature rel old new step <<< "$spec"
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
"$SCRIPTS_DIR/verify.sh" --feature "$feature" ${port_args[@]+"${port_args[@]}"} > "$out/$name.log" 2>&1
rc=$?
set -e
restore
trap - EXIT

# Decides from the log alone. Exit 0 = proven, 3 = the run passed (check did not fail),
# 2 = harness error (infrastructure failure or the expected step did not fail).
check_log() {
  "$PY" -I - "$1" "$2" "$3" <<'PYEOF'
import sys

log, feature, step = sys.argv[1], sys.argv[2], sys.argv[3]
lines = open(log, encoding="utf-8", errors="replace").read().splitlines()
results = [line for line in lines if line.startswith("verify-result:")]
problems = []

if len(results) != 1:
    problems.append(f"expected exactly one verify-result line, found {len(results)}")
elif results[0].startswith("verify-result: pass"):
    print(f"NOT-CAUGHT: verify ran {feature} and every check passed")
    sys.exit(3)
elif results[0].startswith("verify-result: error"):
    problems.append(f"verify stopped before the checks ran: {results[0]}")
elif not results[0].startswith(f"verify-result: fail feature={feature} "):
    problems.append(f"unexpected result line: {results[0]}")

if f"feature: {feature}" not in lines:
    problems.append(f"drive.py never started the feature '{feature}'")

expected = f"  [FAIL] {feature}: {step}"
hits = [line for line in lines if line == expected or line.startswith(expected + " -- ")]
if not hits:
    problems.append(f'no failed step "{step}" for {feature}')

for line in lines:
    if line.startswith("  [FAIL] sign in") or line.startswith("  [FAIL] cdn.tailwindcss.com") \
            or line.startswith("  [FAIL] no request reached a Google-owned host") \
            or (line.startswith(f"  [FAIL] {feature}: unexpected error")):
        problems.append(f"infrastructure or unexpected failure: {line.strip()}")
    if "doctor failed" in line:
        problems.append(line.strip())

if problems:
    print("ERROR: " + "; ".join(problems))
    sys.exit(2)
print("failed as expected: " + hits[0].strip())
sys.exit(0)
PYEOF
}

verdict_rc=0
verdict="$(check_log "$out/$name.log" "$feature" "$step")" || verdict_rc=$?
echo "$verdict" > "$out/$name.verdict"

case "$verdict_rc" in
  0)
    echo "mutate: $name PROVEN. $verdict (verify exit $rc). Log: $out/$name.log"
    exit 0 ;;
  3)
    echo "mutate: $name did NOT fail the $feature check. $verdict. The check is not proving anything." >&2
    exit 1 ;;
  *)
    echo "mutate: $name ERROR, mutation not proven. $verdict (verify exit $rc). Log: $out/$name.log" >&2
    exit 2 ;;
esac
