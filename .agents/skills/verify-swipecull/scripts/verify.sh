#!/usr/bin/env bash
# Entry point. Launches SwipeCull on a free port against a scratch database, checks it
# with doctor.sh, drives the journeys in a browser, keeps the evidence, and cleans up.
#
# Usage: verify.sh [--feature all|swipe-keep-discard|review-undo|delete-commit] [--port N]
#   --port N   use this port; fails if it is busy. Default: an OS-assigned free port.
# Exit 0 only if every check passes. Evidence: <repo>/.verify-evidence/<run-id>/
#
# Machine-readable output (stable; mutate.sh matches on these):
#   verify-run: feature=<f> run=<id> port=<n>                 once setup is done
#   feature: <f>                                              from drive.py, per feature
#   [FAIL] <f>: <step> -- <detail>                            from drive.py, per failed step
#   verify-result: pass feature=<f>                           drive ran and every check passed
#   verify-result: fail feature=<f> drive-rc=<n>              drive ran and a check failed
#   verify-result: error feature=<f> stage=<s> rc=<n>         infrastructure stopped the run
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

usage() { sed -n '2,6p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

FEATURE="all"
PORT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --feature) FEATURE="${2:-}"; shift 2 ;;
    --port) PORT="${2:-}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
done

# Set before any exit path so on_exit can always report a verify-result line.
STAGE="args"
DRIVE_DONE=0
DRIVE_RC=""
EVIDENCE_DIR=""
SCRATCH_DIR=""
PID_FILE=""

on_exit() {
  local rc=$?
  trap - EXIT
  if [ -n "$SCRATCH_DIR" ]; then
    "$SCRIPTS_DIR/cleanup.sh" "$SCRATCH_DIR" "$PID_FILE" || true
  fi
  if [ "$DRIVE_DONE" = 1 ] && [ "$DRIVE_RC" = 0 ]; then
    echo "verify-result: pass feature=$FEATURE"
  elif [ "$DRIVE_DONE" = 1 ]; then
    echo "verify-result: fail feature=$FEATURE drive-rc=$DRIVE_RC"
  else
    echo "verify-result: error feature=$FEATURE stage=$STAGE rc=$rc"
  fi
  [ -n "$EVIDENCE_DIR" ] && echo "evidence kept at: $EVIDENCE_DIR"
  exit "$rc"
}
trap on_exit EXIT
trap 'exit 130' INT TERM

case "$FEATURE" in
  all|swipe-keep-discard|review-undo|delete-commit) ;;
  *) die "unknown feature '$FEATURE'" ;;
esac

STAGE="venv"
[ -x "$PY" ] || die "no Python at $PY. Create the venv: /opt/homebrew/bin/python3.13 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt playwright==1.60.0 && .venv/bin/python -m playwright install chromium"

STAGE="port"
if [ -n "$PORT" ]; then
  [[ "$PORT" =~ ^[0-9]+$ ]] && [ "$PORT" -ge 1024 ] && [ "$PORT" -le 65535 ] \
    || die "--port must be a number from 1024 to 65535"
  if port_in_use "$PORT"; then
    die "port $PORT is busy; choose another with --port or omit --port for a free one"
  fi
else
  PORT="$(free_port)"
fi

RUN_ID="$(date +%Y%m%d-%H%M%S)-$$"
EVIDENCE_DIR="$EVIDENCE_BASE/$RUN_ID"
mkdir -p "$EVIDENCE_DIR"

SCRATCH_DIR="$(mktemp -d "$SCRATCH_BASE/verify-swipecull.XXXXXX")"
: > "$SCRATCH_DIR/$SCRATCH_MARKER"
PID_FILE="$SCRATCH_DIR/server.pid"

export DATABASE_URL="sqlite:///$SCRATCH_DIR/db.sqlite3"
export SECRET_KEY="verify-only-$("$PY" -c 'import secrets; print(secrets.token_hex(24))')"
export DEBUG=True
export ALLOWED_HOSTS="127.0.0.1,localhost"
export GOOGLE_CLIENT_ID=""       # empty on purpose: no Google OAuth in verification
export GOOGLE_CLIENT_SECRET=""
export VERIFY_USERNAME="verify-user"
export VERIFY_PASSWORD="$("$PY" -c 'import secrets; print(secrets.token_urlsafe(18))')"

cd "$REPO_ROOT"
echo "verify-run: feature=$FEATURE run=$RUN_ID port=$PORT"
echo "run: $RUN_ID  port: $PORT  scratch: $SCRATCH_DIR"

STAGE="migrate"
"$PY" manage.py migrate --noinput > "$EVIDENCE_DIR/migrate.log" 2>&1 \
  || { tail -20 "$EVIDENCE_DIR/migrate.log"; die "migrate failed"; }

STAGE="seed-user"
"$PY" manage.py shell -c '
import os
from django.contrib.auth.models import User
User.objects.create_user(os.environ["VERIFY_USERNAME"], password=os.environ["VERIFY_PASSWORD"])
' > "$EVIDENCE_DIR/seed-user.log" 2>&1 || { tail -20 "$EVIDENCE_DIR/seed-user.log"; die "could not create scratch user"; }

STAGE="runserver"
"$PY" manage.py runserver --noreload "127.0.0.1:$PORT" > "$EVIDENCE_DIR/server.log" 2>&1 &
SERVER_PID=$!
echo "$SERVER_PID $PORT" > "$PID_FILE"

code=""
for _ in $(seq 1 60); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/login/" || true)"
  [ "$code" = 200 ] && break
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    tail -20 "$EVIDENCE_DIR/server.log"
    die "runserver exited during startup"
  fi
  sleep 0.5
done
[ "$code" = 200 ] || die "runserver did not answer /login/ with 200 within 30s"

STAGE="doctor"
echo "doctor:"
"$SCRIPTS_DIR/doctor.sh" --scratch "$SCRATCH_DIR" --port "$PORT" | tee "$EVIDENCE_DIR/doctor.txt" \
  || die "doctor failed (see $EVIDENCE_DIR/doctor.txt)"

STAGE="drive"
echo "drive: feature=$FEATURE"
set +e
"$PY" "$SCRIPTS_DIR/drive.py" \
  --base-url "http://127.0.0.1:$PORT" \
  --db "$SCRATCH_DIR/db.sqlite3" \
  --evidence-dir "$EVIDENCE_DIR" \
  --feature "$FEATURE" 2>&1 | tee "$EVIDENCE_DIR/drive.log"
DRIVE_RC=${PIPESTATUS[0]}
set -e
DRIVE_DONE=1

if [ "$DRIVE_RC" -eq 0 ]; then
  echo "RESULT: PASS (all checks)"
else
  echo "RESULT: FAIL (exit $DRIVE_RC); see $EVIDENCE_DIR/drive.log and the FAIL-*.png screenshots"
fi
exit "$DRIVE_RC"
