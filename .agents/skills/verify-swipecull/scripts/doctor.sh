#!/usr/bin/env bash
# Usage: doctor.sh [--scratch DIR --port N]
# Checks the environment, and when given a scratch dir and port, the running app.
# Prints one PASS/FAIL line per check; exits 1 if any check fails.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

SCRATCH=""
PORT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --scratch) SCRATCH="${2:-}"; shift 2 ;;
    --port) PORT="${2:-}"; shift 2 ;;
    *) die "unknown argument: $1" ;;
  esac
done

fails=0
check() { # check <label> <command...>
  local label="$1"; shift
  if "$@" >/dev/null 2>&1; then
    echo "  [PASS] $label"
  else
    echo "  [FAIL] $label"
    fails=$((fails + 1))
  fi
}

echo "doctor: $REPO_ROOT"
check "inside git work tree" git -C "$REPO_ROOT" rev-parse --is-inside-work-tree
echo "  head: $(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown) on $(git -C "$REPO_ROOT" branch --show-current 2>/dev/null || echo '?')"
check "venv python exists ($PY)" test -x "$PY"
check "python >= 3.12" "$PY" -c 'import sys; assert sys.version_info >= (3, 12)'
check "Django importable (requirements.txt)" "$PY" -c 'import django, dj_database_url, allauth'
check "playwright importable" "$PY" -c 'import playwright.sync_api'
check "cdn.tailwindcss.com answers within 15s (the layout loads it)" bash -c '
  code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 15 https://cdn.tailwindcss.com) || code=000
  case "$code" in 2*|3*) exit 0 ;; *) echo "got $code"; exit 1 ;; esac'
check "chromium launches for playwright" "$PY" -c '
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(); b.close()
'

if [ -n "$SCRATCH" ]; then
  check "scratch dir is ours" is_owned_scratch "$SCRATCH"
  check "scratch DB exists" test -f "$SCRATCH/db.sqlite3"
  check "scratch DB has the verify user" "$PY" -c '
import sqlite3, sys
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
n = con.execute("select count(*) from auth_user where username = ?", ("verify-user",)).fetchone()[0]
sys.exit(0 if n == 1 else 1)
' "$SCRATCH/db.sqlite3"
fi

if [ -n "$PORT" ]; then
  pid="$(awk '{print $1}' "$SCRATCH/server.pid" 2>/dev/null || true)"
  if [[ "$pid" =~ ^[0-9]+$ ]]; then
    check "server pid $pid is alive" kill -0 "$pid"
    check "server pid $pid is runserver on port $PORT" bash -c \
      "ps -o command= -p $pid | grep -q 'manage.py runserver.*127.0.0.1:$PORT'"
    listener="$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -1)"
    check "port $PORT is held by server pid $pid" test "$listener" = "$pid"
  else
    check "server pid file present" false
  fi
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/login/" || true)"
  check "GET /login/ returns 200 (got $code)" test "$code" = 200
fi

if [ "$fails" -gt 0 ]; then
  echo "doctor: $fails check(s) failed"
  exit 1
fi
echo "doctor: all checks passed"
