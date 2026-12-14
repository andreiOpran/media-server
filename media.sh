#!/usr/bin/env bash
# Start, stop or check the media server containers.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

usage() {
  echo "Usage: ./media.sh start|stop|status [jellyfin] [qbittorrent] [telegram-bot] [glances] [homepage]" >&2
  echo "No names means all of them." >&2
  echo "       ./media.sh friend rules|add|list|remove" >&2
  exit 2
}

check() {
  if curl -fsS -m 5 -o /dev/null "$2" 2>/dev/null; then
    echo "  up    $1  $2"
  else
    echo "  DOWN  $1  $2"
    failed=1
  fi
}

[[ $# -ge 1 ]] || usage
action=$1
shift
[[ $action != friend ]] || exec ./friend.py "$@"
for name in "$@"; do
  case $name in jellyfin | qbittorrent | telegram-bot | glances | homepage) ;; *) usage ;; esac
done
[[ $# -gt 0 ]] || set -- jellyfin qbittorrent telegram-bot glances homepage

case $action in
  start) docker compose up -d "$@" ;;
  stop) docker compose stop "$@" ;;
  status)
    docker compose ps -a --format 'table {{.Service}}\t{{.Status}}' "$@"
    echo
    port=$(sed -n 's/^HOMEPAGE_PORT=//p' .env 2>/dev/null || true)
    failed=0
    for name in "$@"; do
      case $name in
        jellyfin) check "$name" http://localhost:8096/health ;;
        qbittorrent) check "$name" http://localhost:18080/ ;;
        glances) check "$name" http://localhost:61208/api/4/status ;;
        homepage) check "$name" "http://localhost:${port:-18000}/api/healthcheck" ;;
      esac
    done
    exit "$failed"
    ;;
  *) usage ;;
esac
