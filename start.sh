#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_FILE="$DIR/.monitor.pid"
LOG_FILE="$DIR/monitor.log"
PORT="${1:-8765}"

case "${1:-start}" in
    stop)
        if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
            kill "$(cat "$PID_FILE")"
            rm -f "$PID_FILE"
            echo "GMS Monitor stopped."
        else
            echo "GMS Monitor is not running."
        fi
        ;;
    status)
        if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
            echo "GMS Monitor running (PID $(cat "$PID_FILE"))"
        else
            echo "GMS Monitor is not running."
        fi
        ;;
    *)
        if [ "${1:-}" = "start" ]; then
            PORT="${2:-8765}"
        fi
        if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
            echo "GMS Monitor already running (PID $(cat "$PID_FILE"))."
            exit 0
        fi
        nohup python3 "$DIR/server.py" --port "$PORT" > "$LOG_FILE" 2>&1 &
        echo $! > "$PID_FILE"
        echo "GMS Monitor started on http://0.0.0.0:$PORT (PID $!, log: $LOG_FILE)"
        ;;
esac
