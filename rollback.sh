#!/usr/bin/env bash
# Stop the containers and bring the native services back, with the state they
# had at cutover. Container data stays in ./jellyfin and ./qbittorrent.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
docker compose down
sudo systemctl enable --now jellyfin.service qbittorrent-nox@andrei.service
systemctl --no-pager --lines=0 status jellyfin.service qbittorrent-nox@andrei.service
