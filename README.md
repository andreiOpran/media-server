# Media server

Jellyfin, qBittorrent (with VueTorrent) and a Homepage dashboard (with Glances for server stats), run with Docker Compose on `andrei-ubuntu`. Tailscale and SSH run on the host, not in Docker.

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

To run it from any folder as `media start`, `media stop` and so on:

```bash
ln -s "$PWD/media.sh" ~/.local/bin/media
```

Containers start at boot. One you stopped with `./media.sh stop` stays stopped after a reboot until you start it again.

## Setup on a new machine

1. Copy `.env.example` to `.env` and fill it in.
2. Restore `jellyfin/` and `qbittorrent/` from your backup (see below). Without them, both apps start with empty settings.
3. Run `./media.sh start`.

Media lives in `/srv/media`, and the containers run as user and group 1000.

## Homepage

The dashboard is configured in `homepage/config/`:

- `services.yaml`: links, status dots, and the Jellyfin and qBittorrent widgets. The `Data` group at the end is not shown: it feeds the films, "More stats" and the unfinished films.
- `widgets.yaml`: title and stat tiles (CPU, RAM, temperature, uptime, disk)
- `settings.yaml`: theme and layout
- `custom.css`: the film poster look. It targets stats by position, so check it if you reorder `widgets.yaml`. Its fonts are in `homepage/fonts/` and its [Lucide](https://lucide.dev) icons in `homepage/icons/`. Restart Homepage after adding files there.
- `custom.js`: the films at the top (the 20 newest take turns, tap a poster to stay on one, "Watch" opens it in Jellyfin), "More stats", the unfinished films in the Jellyfin card, and pull down to refresh on touch screens
- `bookmarks.yaml`: empty on purpose, otherwise Homepage adds sample bookmarks

After editing these, press the refresh button at the top right, or pull down from the top on a phone or tablet. If it answers "Host validation failed", add the address you used to `HOMEPAGE_ALLOWED_HOSTS` in `.env`.

The widgets read their credentials from the `HOMEPAGE_VAR_` lines in `.env`. Set them before starting Homepage, or comment out the `widget:` blocks in `services.yaml`. After any change to `.env`, run `./media.sh start homepage`.

If you change the qBittorrent password, update `.env` too. After 5 failed logins qBittorrent blocks Homepage for an hour; restarting qBittorrent clears the block.

Homepage has no login: anyone who can reach port 18000 under an allowed hostname sees the links and stats, the films and their file paths, what is playing, which films you haven't finished, the torrent names and the names of running programs.

"More stats" gets its server numbers from Glances, which only listens on this machine (`127.0.0.1:61208`). Keep it that way: it has no login and shows full command lines. It measures the network every 5 seconds, so the graphs can show the last 5 minutes.

## Subtitles

- **From the download:** files like `Film.srt` often have no language in the name and an old encoding, which turns ă, ș and ț into question marks. After each download, `notify/fix-subtitles.py` adds a repaired copy such as `Film.ro.srt`. It knows Romanian and English. The original stays, because the torrent shares it.
- **From opensubtitles.com:** Jellyfin downloads English and Romanian subtitles for films that don't have them, when a film is added and once a day. Sign in under Dashboard > Plugins > Open Subtitles. The languages are in the settings of the Movies library. The bot renames them to `Film.OpenSubtitles.eng.srt`, so the list in Jellyfin shows where they come from. Those without that word came with the film.
- **Which ones start:** English films start with English subtitles, Romanian films with Romanian ones, and all others with Romanian, or else English. Jellyfin has no setting for this, so the bot adds a copy that is marked as default, such as `Film.en.default.srt`, about a minute after a film arrives. The rule is at the top of `notify/default_subtitles.py`. Your own choice while watching still counts. In your Jellyfin profile, keep the subtitle mode on "Default".

## Share Jellyfin with a friend

Friends get their own Jellyfin account that can only watch: no deleting, downloading or settings. They connect through Tailscale and need a free account there.

1. **Once, before sharing:** run `./media.sh friend rules` and set the rules it prints in Tailscale. They let friends reach Jellyfin only. Without them, a friend can reach everything on this machine, including SSH, qBittorrent and other projects.
2. Run `./media.sh friend add NAME`. It creates the account, and prints the steps to share this machine and a message to send.
3. Ask your friend to open port 18000. It must not load.

`./media.sh friend list` shows who has an account. `./media.sh friend remove NAME` deletes one. Also revoke the invite in Tailscale then.

## Telegram bot

The scripts are in `notify/`:

- **Download finished:** the film with its poster, and the free disk space. qBittorrent runs `download-finished.sh`, which first has Jellyfin scan its library, so the film shows up right away. If there is no poster after 4 minutes, the message comes without one.
- **Disk almost full:** once, when less than 15 GB is free. It can come again after at least 17 GB was free. The limits are at the top of `bot.py`; after changing them, run `docker compose restart telegram-bot`.
- **Add downloads:** send the bot a `.torrent` file. It refuses if the disk has too little space. The answer shows the progress, updated every 15 seconds. `/downloads` shows everything that is downloading, also torrents added in qBittorrent.
- **Find films:** `/get Zodiac` searches FileList. If the name fits several films, it asks which one. Then it shows the 5 best torrents: 1080p first, then the other qualities, with buttons to put 720p or 2160p first. Add `4k`, `720p` or a year to the search, or give the IMDb number or link, such as `/get tt0443706`. An IMDb link sent alone works too, for example shared from the IMDb app. It picks torrents with at least 5 seeders first, then freeleech, since those don't count against the ratio, then a sensible size (4 to 12 GB for 1080p), then those with Romanian subtitles (HD-RO). Each torrent says whether it is freeleech. Tap one and it downloads like a `.torrent` file you sent. It needs `FILELIST_USERNAME` and `FILELIST_PASSKEY` in `.env`. After a refused passkey it stops asking FileList until the bot restarts, since too many refusals block the account.
- **Pause downloads:** `/downloads` has a button for each download to pause or resume it, and one for all of them.
- **Sharing:** `/seeding` shows each finished torrent with its ratio, what it sent and for how long, and stops or starts sharing it. Private sites want a minimum ratio or time before you stop.
- **Overview:** `/status` shows downloads and sharing at once, with the speeds, everything sent so far and the free space. Its button, or `/slow`, turns on qBittorrent's alternative speed limits, set under Options > Speed.
- **Stuck downloads:** once, when a torrent got no data for an hour, with a button to remove it.
- **Delete films:** send `/delete`, or press "Free up space" under the disk alert. It shows how long the film was shared and asks before deleting, then removes the film from Jellyfin and its torrent from qBittorrent, with all files. Films only, not series. If you delete a torrent in qBittorrent instead, the bot notices within a minute and has Jellyfin scan its library.

`bot.py` runs in the `telegram-bot` container and only answers the chat in `TELEGRAM_CHAT_ID`.

To set it up, or to use another bot, run `./notify/telegram-setup.py` and follow the steps. Anyone who has the bot's token in `.env` controls the bot. If it leaks, send `/revoke` to @BotFather and run the script again. Telegram can read the messages.

qBittorrent keeps the command in its own settings, so on a new setup enter it under Options > Downloads > Run external program on torrent finished: `/notify/download-finished.sh "%N" "%F"`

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
