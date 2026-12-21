#!/usr/bin/env bash
# Usage: cleanup.sh <scratch-dir> [pid-file]
# Stops only the runserver recorded in pid-file (its command line must still match),
# then removes only a verify-swipecull scratch dir. Evidence lives outside scratch and is kept.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

scratch="${1:-}"
pid_file="${2:-}"

if [ -n "$pid_file" ] && [ -f "$pid_file" ]; then
  read -r pid port < "$pid_file" || true
  if [[ "${pid:-}" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
    cmd="$(ps -o command= -p "$pid" 2>/dev/null || true)"
    case "$cmd" in
      *"manage.py runserver"*"127.0.0.1:${port:-x}"*)
        kill -TERM "$pid" 2>/dev/null || true
        for _ in $(seq 1 50); do
          kill -0 "$pid" 2>/dev/null || break
          sleep 0.1
        done
        if kill -0 "$pid" 2>/dev/null; then
          kill -KILL "$pid" 2>/dev/null || true
          echo "cleanup: killed runserver pid $pid (did not exit on TERM)"
        else
          echo "cleanup: stopped runserver pid $pid"
        fi
        ;;
      *)
        echo "cleanup: pid $pid is not our runserver on port ${port:-?}; leaving it alone"
        ;;
    esac
  else
    echo "cleanup: recorded server pid is already gone"
  fi
  rm -f "$pid_file"
fi

if [ -n "$scratch" ]; then
  if is_owned_scratch "$scratch"; then
    rm -rf -- "$scratch"
    echo "cleanup: removed scratch dir $scratch"
  elif [ -e "$scratch" ]; then
    echo "cleanup: refusing to remove $scratch (not a verify-swipecull scratch dir)" >&2
    exit 1
  fi
fi
