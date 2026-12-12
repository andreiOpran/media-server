# Media server

Jellyfin, qBittorrent (with VueTorrent) and a Homepage dashboard, run with Docker Compose on `andrei-ubuntu`. Tailscale and SSH run on the host, not in Docker.

| Service | Address (over Tailscale) |
|---|---|
| Homepage | http://andrei-ubuntu:18000 |
| Jellyfin | http://andrei-ubuntu:8096 |
| qBittorrent | http://andrei-ubuntu:18080 |

## Commands

```bash
./media.sh start            # start everything
./media.sh stop             # stop everything
./media.sh status           # container state and whether each page answers

./media.sh stop homepage    # any command also takes service names
```

Containers start at boot. One you stopped with `./media.sh stop` stays stopped after a reboot until you start it again.

## Setup on a new machine

1. Copy `.env.example` to `.env` and fill it in.
2. Restore `jellyfin/` and `qbittorrent/` from your backup (see below). Without them, both apps start with empty settings.
3. Run `./media.sh start`.

Media lives in `/srv/media`, and the containers run as user and group 1000.

## Homepage

The dashboard is configured in `homepage/config/`:

- `services.yaml`: links, status dots, and the Jellyfin and qBittorrent widgets
- `widgets.yaml`: title and stat tiles (CPU, RAM, temperature, uptime, disk)
- `settings.yaml`: theme and layout
- `custom.css`: page width and tile styling. It targets tiles by position, so check it if you reorder `widgets.yaml`.
- `bookmarks.yaml`: empty on purpose, otherwise Homepage adds sample bookmarks

After editing these, press the refresh icon at the bottom of the page. If it answers "Host validation failed", add the address you used to `HOMEPAGE_ALLOWED_HOSTS` in `.env`.

The widgets read their credentials from the `HOMEPAGE_VAR_` lines in `.env`. They are commented out in `services.yaml` until those are filled in: set the credentials first, then uncomment the `widget:` blocks. After any change to `.env`, run `./media.sh start homepage`.

If you change the qBittorrent password, update `.env` too. After 5 failed logins qBittorrent blocks Homepage for an hour; restarting qBittorrent clears the block.

Homepage has no login: anyone who can reach port 18000 under an allowed hostname sees the links and stats, what is playing and the torrent names.

## VueTorrent

VueTorrent is served from `qbittorrent/vuetorrent/`. As shipped, it overlaps the iPhone status bar when opened from the home screen. After replacing that folder with a new version, reapply the fix:

```bash
./patch-vuetorrent.sh
```

It backs up the original `index.html` to `backups/`, does nothing if the fix is already there, and stops without changes if the new version looks different.

## What isn't in Git

- `.env`
- `jellyfin/` and `qbittorrent/`: databases, password hashes and access tokens. **Back these up separately.** Stop the containers first so the databases are copied cleanly.
- `backups/`: originals saved before config changes. Not a backup of the apps.

## Notes

- All containers use host networking, because ports published by Docker bypass ufw.
- Jellyfin's database stores absolute `/var/lib/jellyfin/...` paths, so keep the container paths in `compose.yaml` as they are.
