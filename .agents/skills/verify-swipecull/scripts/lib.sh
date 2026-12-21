#!/usr/bin/env bash
# Shared helpers for verify-swipecull. Sourced by the other scripts; not run directly.
# Paths resolve through `pwd -P`, so the scripts behave the same when reached via the
# .claude/skills/verify-swipecull symlink or the canonical .agents/skills path.

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
SKILL_DIR="$(cd "$SCRIPTS_DIR/.." && pwd -P)"
REPO_ROOT="$(cd "$SKILL_DIR/../../.." && pwd -P)"

PY="${VERIFY_PYTHON:-$REPO_ROOT/.venv/bin/python}"
SCRATCH_BASE="${TMPDIR:-/tmp}"
SCRATCH_BASE="${SCRATCH_BASE%/}"
SCRATCH_MARKER=".verify-swipecull-scratch"
EVIDENCE_BASE="$REPO_ROOT/.verify-evidence"

die() {
  echo "verify-swipecull: $*" >&2
  exit 1
}

# Succeeds (exit 0) when something is already listening on 127.0.0.1:$1.
port_in_use() {
  python3 -c '
import socket, sys
s = socket.socket()
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(0)
finally:
    s.close()
sys.exit(1)
' "$1"
}

# Prints a port the OS says is free right now.
free_port() {
  python3 -c '
import socket
s = socket.socket()
s.bind(("127.0.0.1", 0))
print(s.getsockname()[1])
s.close()
'
}

# A scratch dir is ours only if it sits directly under the scratch base, was
# created with the verify-swipecull prefix, and carries our marker file.
is_owned_scratch() {
  local p="$1"
  [ -n "$p" ] || return 1
  case "$p" in
    */..*|*/.*/*) return 1 ;;
    "$SCRATCH_BASE"/verify-swipecull.*) ;;
    *) return 1 ;;
  esac
  [ -d "$p" ] && [ -f "$p/$SCRATCH_MARKER" ]
}
