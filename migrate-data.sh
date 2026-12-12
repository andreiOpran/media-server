#!/usr/bin/env bash
# Copy native Jellyfin/qBittorrent state into DEST. Only reads the native side.
# Usage: migrate-data.sh DEST   (set SUDO=sudo to include root-only files)
set -euo pipefail
dest=${1:?usage: migrate-data.sh DEST}
SUDO=${SUDO:-}
qconf=/home/andrei/.config/qBittorrent
qdata=/home/andrei/.local/share/qBittorrent
vue=/home/andrei/.local/share/vuetorrent-skin/vuetorrent

if [[ -e $dest/jellyfin || -e $dest/qbittorrent ]]; then
  echo "Refusing: $dest/jellyfin or $dest/qbittorrent already exists." >&2
  exit 1
fi

mkdir -p "$dest"/jellyfin/{data,config,cache,log} "$dest"/qbittorrent/{config/qBittorrent,vuetorrent}

own=(--chown=1000:1000)
[[ -n $SUDO ]] || own=(--no-owner --no-group)
$SUDO rsync -a "${own[@]}" /var/lib/jellyfin/ "$dest/jellyfin/data/"
$SUDO rsync -a "${own[@]}" /etc/jellyfin/ "$dest/jellyfin/config/"
$SUDO rsync -a "${own[@]}" --exclude=/transcodes /var/cache/jellyfin/ "$dest/jellyfin/cache/"

# The image keeps both qBittorrent dirs (config + data) in one place.
rsync -a --exclude=ipc-socket --exclude=lockfile "$qdata/" "$dest/qbittorrent/config/qBittorrent/"
rsync -a --exclude=ipc-socket --exclude=lockfile "$qconf/" "$dest/qbittorrent/config/qBittorrent/"
rsync -a "$vue/" "$dest/qbittorrent/vuetorrent/"
sed -i 's|^WebUI\\RootFolder=.*|WebUI\\RootFolder=/vuetorrent|' "$dest/qbittorrent/config/qBittorrent/qBittorrent.conf"
grep -q '^WebUI\\RootFolder=/vuetorrent$' "$dest/qbittorrent/config/qBittorrent/qBittorrent.conf"
