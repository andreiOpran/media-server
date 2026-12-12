#!/usr/bin/env bash
# Stop the native services, copy their state, start the containers.
# Nothing native is deleted. Undo with ./rollback.sh
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
units=(jellyfin.service qbittorrent-nox@andrei.service)

[[ $EUID -ne 0 ]] || { echo "Run as andrei, not root (it calls sudo itself)." >&2; exit 1; }
[[ ! -e jellyfin && ! -e qbittorrent ]] || { echo "jellyfin/ or qbittorrent/ already exists here; move them away first." >&2; exit 1; }
docker compose config -q
docker compose pull -q
sudo -v

trap 'echo; echo "FAILED. Go back to native with: ./rollback.sh" >&2' ERR

echo "Stopping native services (disabled at boot, not removed)..."
sudo systemctl disable --now "${units[@]}"

echo "Copying state..."
SUDO=sudo ./migrate-data.sh "$PWD"

echo "Starting containers..."
docker compose up -d

wait_http() {
  for _ in $(seq 60); do
    if curl -fsS -o /dev/null "$2" 2>/dev/null; then echo "OK  $1  $2"; return 0; fi
    sleep 2
  done
  echo "No answer from $1 at $2" >&2
  return 1
}
wait_http Jellyfin http://localhost:8096/health
wait_http qBittorrent http://localhost:18080/
echo "Done. Test both, and use ./rollback.sh to go back."
