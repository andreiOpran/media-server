#!/usr/bin/env python3
"""Telegram bot for the media server.

- /delete removes films. It goes through qBittorrent and Jellyfin, so a film is
  gone from both, and never touches files itself.
- A .torrent file sent to it starts downloading, and the answer shows the progress.
- /downloads shows everything that is downloading, and pauses or resumes it.
- /seeding shows what is shared, and stops or starts sharing.
- /status shows both at once, and turns qBittorrent's slow mode on or off.
- /get searches FileList for a film, and downloads the torrent that is picked.
- It tells when a download is stuck.
- It warns when the disk is almost full.
- Next to that, it picks the subtitles that films start with (default_subtitles.py).

Only answers the chat in TELEGRAM_CHAT_ID.
"""
import hashlib
import http.cookiejar
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import default_subtitles

LOW = 15  # GB free: below this, send one alert
OK = 17  # GB free: from here on, the next alert is armed again
CONFIRM = 300  # seconds a "Delete" button works
UPDATE = 15  # seconds between progress updates
STUCK = 3600  # seconds without any data before a download counts as stuck
MOST = 30  # films in the list, largest first
LARGEST_TORRENT = 10_000_000  # bytes, of the .torrent file itself
SEEDERS = 5  # fewer than this, and a torrent is a last resort
CHOICES = 5  # torrents to pick from
# GB a film should have: smaller ones look worse, larger ones take long.
SENSIBLE = {"720p": (2, 8), "1080p": (4, 12), "2160p": (10, 40)}
FILMS = 8  # films to pick from, when a name fits several

TELEGRAM = "https://api.telegram.org"
JELLYFIN = "http://127.0.0.1:8096"
QBITTORRENT = "http://127.0.0.1:18080"
FILELIST = "https://filelist.io"
# Filme HD, Filme HD-RO and Filme 4K. Not the Blu-Ray discs, they are folders of files.
CATEGORIES = "4,19,6"
MEDIA = "/srv/media"
SENT = Path("/state/disk-alert-sent")  # on disk, so a restart doesn't repeat the alert
WATCHED = Path("/state/downloads.json")

TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT = os.environ.get("TELEGRAM_CHAT_ID", "")


class Problem(Exception):
    """Something to tell in the chat."""


last_log = None


def log(*words):
    global last_log
    line = " ".join(map(str, words))
    if line != last_log:  # a server that is down would fill the log
        print(line, file=sys.stderr, flush=True)
    last_log = line


def amount(size):
    return f"{size / 1e9:.1f} GB" if size >= 999.5e6 else f"{size / 1e6:.0f} MB"


def duration(seconds):
    days, hours, minutes = seconds // 86400, seconds // 3600 % 24, seconds // 60 % 60
    if days:
        return f"{days} day{'s' if days > 1 else ''}" + (f" {hours} h" if hours else "")
    if hours:
        return f"{hours} h" + (f" {minutes} min" if minutes else "")
    return f"{max(minutes, 1)} min"


def short(name):
    """Some.Film.1988.1080p-GROUP becomes Some Film (1988). Same as in download-finished.sh."""
    words = re.sub(r"[._\s]+", " ", name).strip()
    if found := re.match(r"(.+ S\d{2}(E\d{2,3})*)( |$)", words, re.I):
        return found[1]
    if found := re.match(r"(.*[^ (\[]) ?[ (\[]((19|20)\d{2})([\]) ]|$)", words):
        return f"{found[1]} ({found[2]})"
    return name


def free():
    return shutil.disk_usage(MEDIA).free


def rate(speed):
    return f"{speed / 1e6:.1f} MB/s" if speed >= 1e6 else f"{speed / 1e3:.0f} KB/s"


# Telegram

def telegram(method, **params):
    request = urllib.request.Request(
        f"{TELEGRAM}/bot{TOKEN}/{method}",
        json.dumps(params).encode(),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=70) as answer:
        return json.load(answer)["result"]


def attachment(file_id):
    path = telegram("getFile", file_id=file_id)["file_path"]
    with urllib.request.urlopen(f"{TELEGRAM}/file/bot{TOKEN}/{path}", timeout=60) as answer:
        return answer.read()


def button(text, data):
    return [{"text": text, "callback_data": data}]


def say(text, buttons=(), message=None):
    """Sends a message, or changes one that is already there. Returns its ID."""
    where = {"message_id": message} if message else {}
    try:
        return telegram(
            "editMessageText" if message else "sendMessage",
            chat_id=CHAT,
            text=text,
            reply_markup={"inline_keyboard": list(buttons)},
            **where,
        )["message_id"]
    except urllib.error.HTTPError as error:
        if message and b"not modified" in error.read():
            return message
        raise


# Jellyfin

def jellyfin(path, method="GET", **params):
    request = urllib.request.Request(
        f"{JELLYFIN}{path}?{urllib.parse.urlencode(params)}",
        headers={"Authorization": f'MediaBrowser Token="{os.environ["JELLYFIN_KEY"]}"'},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            body = answer.read()
    except OSError as error:
        log("Jellyfin:", error)
        raise Problem("Jellyfin doesn't answer.") from None
    return json.loads(body) if body else None


def films():
    """All films, largest first."""
    items = jellyfin(
        "/Items",
        userId=os.environ["JELLYFIN_USER_ID"],
        recursive="true",
        includeItemTypes="Movie",
        collapseBoxSetItems="false",
        fields="MediaSources",
    )["Items"]
    found = []
    for item in items:
        files = {source["Path"]: source.get("Size") or 0 for source in item["MediaSources"]}
        seen = item.get("UserData", {})
        year = item.get("ProductionYear")
        found.append({
            "id": item["Id"],
            "name": item["Name"] + (f" ({year})" if year else ""),
            "files": list(files),
            "size": sum(files.values()),
            "note": ", watched" if seen.get("Played")
            else ", unfinished" if seen.get("PlaybackPositionTicks") else "",
        })
    return sorted(found, key=lambda film: -film["size"])


def scan_library():
    """Without this, Jellyfin only notices changes after a minute or two."""
    try:
        jellyfin("/Library/Refresh", "POST")
    except Problem:
        pass  # it looks by itself later


# qBittorrent

class QBittorrent:
    """Calls the API, and logs in when needed."""

    def __init__(self):
        self.opener = None
        self.refused = False

    def send(self, path, torrent=None, **params):
        request = urllib.request.Request(
            f"{QBITTORRENT}/api/v2/{path}", urllib.parse.urlencode(params).encode()
        )
        if torrent:
            edge = secrets.token_hex(16)
            request.data = (
                f'--{edge}\r\nContent-Disposition: form-data; name="torrents"; filename="file.torrent"\r\n'
                "Content-Type: application/x-bittorrent\r\n\r\n"
            ).encode() + torrent + f"\r\n--{edge}--\r\n".encode()
            request.add_header("Content-Type", f"multipart/form-data; boundary={edge}")
        with self.opener.open(request, timeout=30) as answer:
            return answer.read().decode()

    def login(self):
        # Never again after a wrong password: 5 failures block Homepage too.
        if not self.refused:
            self.opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
            )
            answer = self.send(
                "auth/login",
                username=os.environ["QBITTORRENT_USERNAME"],
                password=os.environ["QBITTORRENT_PASSWORD"],
            )
            self.refused = answer != "Ok."
        if self.refused:
            self.opener = None
            raise Problem("qBittorrent doesn't accept the login in .env.")

    def __call__(self, path, torrent=None, **params):
        try:
            if self.opener:
                try:
                    return self.send(path, torrent, **params)
                except urllib.error.HTTPError as error:
                    if error.code != 403:  # 403: logged out
                        raise
            self.login()
            return self.send(path, torrent, **params)
        except OSError as error:
            self.opener = None
            log("qBittorrent:", error)
            raise Problem("qBittorrent doesn't answer.") from None

    def torrents(self):
        return json.loads(self("torrents/info"))

    def files(self):
        """The paths of all files that belong to a torrent."""
        return {
            os.path.join(torrent["save_path"], file["name"])
            for torrent in self.torrents()
            for file in json.loads(self("torrents/files", hash=torrent["hash"]))
        }


qbittorrent = QBittorrent()


def inside(file, torrent):
    path = torrent["content_path"].rstrip("/")
    return file == path or file.startswith(path + "/")


def torrents_of(film):
    """The torrents a film came from. Empty if it wasn't downloaded there."""
    found = [
        torrent
        for torrent in qbittorrent.torrents()
        if any(inside(file, torrent) for file in film["files"])
    ]
    for torrent in found:
        # Files loose in the download folder: the path says nothing about which.
        if torrent["content_path"].rstrip("/") == torrent["save_path"].rstrip("/"):
            raise Problem(f"Can't tell which files belong to {torrent['name']}. Delete it in qBittorrent.")
    return found


# FileList

class FileList:
    """Searches FileList. Its links hold the passkey, so they never get logged or shown."""

    def __init__(self):
        self.refused = False

    def get(self, path, **params):
        user, key = os.environ.get("FILELIST_USERNAME"), os.environ.get("FILELIST_PASSKEY")
        if not user or not key:
            raise Problem("/get needs FILELIST_USERNAME and FILELIST_PASSKEY in .env.")
        # Never again after a refusal: too many of them get the account blocked.
        if self.refused:
            raise Problem("FileList didn't accept the username and passkey in .env.")
        query = urllib.parse.urlencode({**params, "username": user, "passkey": key})
        request = urllib.request.Request(f"{FILELIST}/{path}?{query}", headers={"User-Agent": "media-server"})
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                return answer.read(LARGEST_TORRENT + 1)
        except urllib.error.HTTPError as error:
            log("FileList: HTTP", error.code)  # the error itself could show the address
            if error.code == 403:
                self.refused = True
                raise Problem("FileList didn't accept the username and passkey in .env.") from None
            if error.code == 429:
                raise Problem("FileList allows 150 searches an hour. Try again later.") from None
            raise Problem("FileList doesn't work right now. Try again later.") from None
        except OSError as error:
            log("FileList:", type(error).__name__)
            raise Problem("FileList doesn't answer.") from None

    def search(self, **params):
        found = json.loads(self.get("api.php", action="search-torrents", category=CATEGORIES, **params))
        return found if isinstance(found, list) else []

    def torrent(self, number):
        data = self.get("download.php", id=number)
        if len(data) > LARGEST_TORRENT:
            raise Problem("This file is too large for a .torrent file.")
        return data


filelist = FileList()


def quality(torrent):
    if found := re.search(r"\b(2160p|1080p|720p)\b", torrent["name"], re.I):
        return found[1].lower()
    return "2160p" if "4K" in torrent["category"] else None


def wanted(text):
    """What to search for, the quality, and the year if one was typed."""
    words = text.split()
    pick = "1080p"
    for word in list(words):
        if word.lower() in ("4k", "uhd", "2160p", "1080p", "720p"):
            pick = {"4k": "2160p", "uhd": "2160p"}.get(word.lower(), word.lower())
            words.remove(word)
    year = next((word for word in words if re.fullmatch(r"(19|20)\d{2}", word)), None)
    if year and len(words) > 1:
        words.remove(year)
    return " ".join(words), pick, year


# .torrent files

def decode(data, at=0):
    """Reads one bencoded value. Returns it and where it ends."""
    kind = data[at:at + 1]
    if kind == b"i":
        end = data.index(b"e", at)
        return int(data[at + 1:end]), end + 1
    if kind in (b"l", b"d"):
        values, at = [], at + 1
        while data[at:at + 1] != b"e":
            value, at = decode(data, at)
            values.append(value)
            if kind == b"d" and value == b"info" and len(values) % 2:
                # The hash is made from these exact bytes.
                start = at
                info, at = decode(data, at)
                values.append({**info, "raw": data[start:at]})
        return (values if kind == b"l" else dict(zip(values[::2], values[1::2]))), at + 1
    colon = data.index(b":", at)
    end = colon + 1 + int(data[at:colon])
    if end > len(data):
        raise ValueError("cut off")
    return data[colon + 1:end], end


def read_torrent(data):
    """Name, size and hash. The last two are None for the rare v2-only torrents."""
    try:
        info = decode(data)[0][b"info"]
        name = info[b"name"].decode(errors="replace")
        if b"pieces" not in info:
            return name, None, None
        size = info.get(b"length") or sum(file[b"length"] for file in info[b"files"])
        return name, size, hashlib.sha1(info["raw"]).hexdigest()
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Problem("This isn't a valid .torrent file.") from None


# The conversation

def show_list(message=None):
    found = films()
    if not found:
        return say(f"There are no films in Jellyfin. {amount(free())} free.", message=message)
    text = f"{amount(free())} free. Which film do you want to delete?"
    if len(found) > MOST:
        text += f"\nThese are the {MOST} largest."
    say(
        text,
        [button(f"{film['name']}, {amount(film['size'])}{film['note']}", f"ask:{film['id']}") for film in found[:MOST]],
        message,
    )


def pick(film_id):
    """The film and its torrents, and the other films those torrents hold."""
    found = films()
    film = next((film for film in found if film["id"] == film_id), None)
    if not film:
        raise Problem("This film isn't in Jellyfin anymore.")
    torrents = torrents_of(film)
    others = [
        other
        for other in found
        if other is not film
        and any(inside(file, torrent) for file in other["files"] for torrent in torrents)
    ]
    return film, others, torrents


def ask(film_id, message):
    film, others, torrents = pick(film_id)
    text = f"🗑️ Delete {film['name']}?"
    if others:
        text += "\n\nThey were downloaded together, so this also deletes:\n"
        text += "\n".join(other["name"] for other in others)
    size = film["size"] + sum(other["size"] for other in others)
    text += f"\n\nThis frees {amount(size)} and can't be undone."
    for torrent in torrents:
        # Private sites want a minimum, so this shows if it is too soon.
        text += f"\n\nShared for {duration(torrent['seeding_time'])}, ratio {max(torrent['ratio'], 0):.2f}."
        text += " Deleting also stops sharing it."
    # How many films the question was about, so the answer can't cover more.
    data = f"del:{film['id']}:{int(time.time())}:{len(others)}"
    say(text, [button("Delete", data), button("Cancel", "list")], message)


def search(text):
    """/get NAME: the films that fit, or the torrents if only one does."""
    if text.lower().startswith("tt") or "imdb.com" in text:
        if found := re.search(r"tt\d+", text):
            return choose(found[0], wanted(text.replace(found[0], ""))[1])
    name, pick, year = wanted(text)
    if not name:
        return say("Which film? For example:\n/get Zodiac\n/get Zodiac 2007 4k\n/get tt0443706 720p")
    torrents = filelist.search(type="name", query=name)
    films = {}
    for torrent in torrents:
        if torrent.get("imdb"):
            films.setdefault(torrent["imdb"], []).append(torrent)
    if year:
        films = {imdb: each for imdb, each in films.items() if any(year in t["name"] for t in each)}
    if not films:
        return say(f"Nothing on FileList for {name}" + (f" from {year}" if year else "") + ".")
    if len(films) == 1:
        return choose(next(iter(films)), pick)
    # The most downloaded first: that is usually the one meant.
    order = sorted(films.items(), key=lambda item: -sum(t["times_completed"] for t in item[1]))
    say(
        "🎬 Which film?",
        [button(title(each), f"film:{imdb}:{pick}") for imdb, each in order[:FILMS]],
    )


def title(torrents):
    """The name most torrents of a film give, such as Zodiac (2007)."""
    names = [short(torrent["name"]) for torrent in torrents]
    return max(set(names), key=names.count)


def choose(imdb, pick, message=None):
    """The best torrents of a film: the quality asked for first, then the others."""
    torrents = [t for t in filelist.search(type="imdb", query=imdb) if quality(t)]
    if not torrents:
        return say("Nothing on FileList for this film.", message=message)
    name = title(torrents)
    others = sorted({quality(t) for t in torrents} - {pick}, key=lambda q: int(q[:-1]))
    switch_to = [[{"text": f"{other} first", "callback_data": f"film:{imdb}:{other}"} for other in others]]

    def sensible(torrent):
        low, high = SENSIBLE[quality(torrent)]
        return low <= torrent["size"] / 1e9 <= high

    def rank(torrent):
        # Freeleech downloads don't count against the ratio on FileList.
        return (
            quality(torrent) != pick,
            torrent["seeders"] < SEEDERS,
            not torrent["freeleech"],
            not sensible(torrent),
            "HD-RO" not in torrent["category"],
            -torrent["seeders"],
        )

    best = sorted(torrents, key=rank)[:CHOICES]
    space = free()
    lines = []
    for number, torrent in enumerate(best, 1):
        notes = [amount(torrent["size"]), f"{torrent['seeders']} seeders"]
        if "HD-RO" in torrent["category"]:
            notes.append("Romanian subtitles")
        if torrent["seeders"] < SEEDERS:
            notes.append("few seeders, could be slow")
        low, high = SENSIBLE[quality(torrent)]
        if torrent["size"] > space:
            notes.append("doesn't fit")
        elif torrent["size"] / 1e9 > high:
            notes.append("large")
        elif torrent["size"] / 1e9 < low:
            notes.append("small, may look worse")
        lines.append(f"{number}. {tags(torrent)} {quality(torrent)}\n{torrent['name']}\n{', '.join(notes)}")
    found = sum(quality(t) == pick for t in torrents)
    head = f"🎬 {name}, {pick} first" + ("" if found else f" (FileList has no {pick})")
    say(
        f"{head}:\n\n" + "\n\n".join(lines) + f"\n\n{amount(space)} free. Which one?",
        [
            button(f"{number}. {tags(t)} {quality(t)}, {amount(t['size'])}, {t['seeders']} seeders", f"take:{t['id']}")
            for number, t in enumerate(best, 1)
        ] + (switch_to if others else []),
        message,
    )


def tags(torrent):
    """Large, so freeleech stands out."""
    found = "🟢 [FREELEECH]" if torrent["freeleech"] else "🔴 [NOT FREELEECH]"
    return found + (" ⏫ [DOUBLE UP]" if torrent.get("doubleup") else "")


def take(number, message):
    data = filelist.torrent(int(number))
    say(f"Picked:\n{read_torrent(data)[0]}", message=message)
    add(data)  # with its own message, which shows the progress


def delete(film_id, asked, expected, message):
    if time.time() - int(asked) > CONFIRM:
        return ask(film_id, message)
    film, others, torrents = pick(film_id)
    if len(others) != int(expected):
        return ask(film_id, message)
    doomed = [film, *others]
    playing = {session.get("NowPlayingItem", {}).get("Id") for session in jellyfin("/Sessions")}
    if playing & {each["id"] for each in doomed}:
        raise Problem(f"{film['name']} is being watched right now.")

    say(f"Deleting {film['name']}...", message=message)
    log("Deleting:", ", ".join(each["name"] for each in doomed))
    files = [file for each in doomed for file in each["files"]]
    if torrents:
        qbittorrent("torrents/delete", hashes="|".join(t["hash"] for t in torrents), deleteFiles="true")
        wait_until_gone(files)
    # Also removes what qBittorrent leaves behind, such as added subtitles.
    for each in doomed:
        try:
            jellyfin(f"/Items/{each['id']}", "DELETE")
        except Problem:
            pass  # checked below. Without files, Jellyfin drops the film by itself.
    if left := wait_until_gone(files):
        log("Still there:", left)
        raise Problem(f"{film['name']} couldn't be deleted completely. Check it in Jellyfin.")
    scan_library()
    names = "\n".join(each["name"] for each in doomed)
    say(f"✅ Deleted:\n{names}\n\n{amount(free())} free.", [button("Delete another film", "list")], message)


def add_document(document):
    if not document.get("file_name", "").lower().endswith(".torrent"):
        raise Problem("I can only use .torrent files.")
    if document.get("file_size", 0) > LARGEST_TORRENT:
        raise Problem("This file is too large for a .torrent file.")
    add(attachment(document["file_id"]))


def add(data):
    name, size, code = read_torrent(data)
    torrents = qbittorrent.torrents()
    if known := next((torrent for torrent in torrents if torrent["hash"] == code), None):
        return say(f"Already in qBittorrent, {known['progress']:.0%} done:\n{name}")

    space = [button("Free up space", "free")]
    if size and size > free():
        return say(
            f"💾 Not enough space, so I didn't add it:\n{name}\n\n"
            f"It needs {amount(size)}, and {amount(free())} is free. Free up space, then send it again.",
            space,
        )
    if qbittorrent("torrents/add", data) != "Ok.":
        raise Problem(f"qBittorrent didn't accept it:\n{name}")
    log("Added:", name)
    note, low = "", False
    if size:
        # What the other downloads still need counts too.
        left = free() - size - sum(torrent["amount_left"] for torrent in torrents)
        low = left < LOW * 1e9
        note = f"About {amount(left)} will be free afterwards." if left > 0 else (
            "The disk will be full before all downloads are finished."
        )
    text = f"⬇️ Downloading:\n{short(name)}\n" + (f"{amount(size)}\n" if size else "")
    message = say(f"{text}\n{note}", progress_buttons(code, low) if code else space if low else ())
    if code:
        watched["messages"][code] = {"id": message, "name": short(name), "note": note, "low": low}
        save_watched()


# Downloads

def load_watched():
    try:
        return json.loads(WATCHED.read_text())
    except (OSError, ValueError):
        return {"messages": {}, "told": []}


def save_watched():
    new = WATCHED.with_suffix(".new")
    new.write_text(json.dumps(watched))
    new.replace(WATCHED)


# "messages": the messages that show progress, by torrent. "told": the torrents
# that were reported as stuck.
watched = load_watched()
known = set()  # torrents at the last check
idle = {}  # bytes a torrent had, and since when
shown = {}  # last text of a message, to change it only when needed


def progress(torrent):
    """A bar, and a line about how it is going."""
    done = torrent["progress"]
    blocks = int(done * 10)
    state = torrent["state"]
    if state in ("pausedDL", "stoppedDL"):
        now = "paused"
    elif state in ("queuedDL", "allocating"):
        now = "waiting for its turn"
    elif state.startswith("checking"):
        now = "checking files"
    elif state in ("error", "missingFiles"):
        now = "stopped by an error, see qBittorrent"
    elif torrent["dlspeed"] < 10_000:
        now = "waiting for data"
    else:
        now = rate(torrent["dlspeed"])
        if 0 < torrent["eta"] < 8640000:  # qBittorrent's "never"
            now += f", about {duration(torrent['eta'])} left"
    # Rounded down, so 100% means finished.
    return (
        f"{'▓' * blocks}{'░' * (10 - blocks)} {int(done * 100)}%\n"
        f"{amount(torrent['completed'])} of {amount(torrent['size'])}, {now}"
    )


def stopped(torrent):
    return torrent["state"] in ("pausedDL", "pausedUP", "stoppedDL", "stoppedUP")


def label(torrent, size=30):
    name = short(torrent["name"])
    return name if len(name) <= size else name[:size - 1] + "…"


def finished(torrent):
    return torrent["progress"] >= 1


def switches(torrents, view, start, stop):
    """A button for each torrent, and buttons for all of them."""
    buttons = [
        button(f"{'▶️ ' + start if stopped(torrent) else '⏸️ ' + stop} {label(torrent)}",
               f"{'go' if stopped(torrent) else 'halt'}:{view}:{torrent['hash']}")
        for torrent in torrents[:MOST]
    ]
    row = []
    if any(not stopped(torrent) for torrent in torrents):
        row.append({"text": f"⏸️ {stop} all", "callback_data": f"halt:{view}:all"})
    if any(stopped(torrent) for torrent in torrents):
        row.append({"text": f"▶️ {start} all", "callback_data": f"go:{view}:all"})
    return [*buttons, row, button("Refresh", "downloads" if view == "dl" else "seeding")]


def newest_first(torrents):
    return sorted(torrents, key=lambda torrent: -torrent["added_on"])


def show_downloads(message=None):
    active = newest_first(t for t in qbittorrent.torrents() if not finished(t))
    if not active:
        return say("Nothing is downloading.", message=message)
    text = "\n\n".join(
        f"{'⏸️' if stopped(torrent) else '⬇️'} {short(torrent['name'])}\n{progress(torrent)}" for torrent in active[:MOST]
    )
    if len(active) > MOST:
        text += f"\n\nAnd {len(active) - MOST} more, see qBittorrent."
    say(text, switches(active, "dl", "Resume", "Pause"), message)


def sharing(torrent):
    """How sharing is going, and how much it shared so far."""
    state = torrent["state"]
    if stopped(torrent):
        now = "not sharing"
    elif state in ("error", "missingFiles"):
        now = "stopped by an error, see qBittorrent"
    elif state == "queuedUP":
        now = "waiting for its turn"
    elif state.startswith("checking"):
        now = "checking files"
    elif torrent["upspeed"] >= 10_000:
        now = f"sharing at {rate(torrent['upspeed'])}"
    else:
        now = "sharing, nobody is downloading"
    return (
        f"{now}\nratio {max(torrent['ratio'], 0):.2f}, "
        f"{amount(torrent['uploaded'])} sent in {duration(torrent['seeding_time'])}"
    )


def show_seeding(message=None):
    done = newest_first(t for t in qbittorrent.torrents() if finished(t))
    if not done:
        return say("Nothing is finished, so nothing is shared.", message=message)
    text = "\n\n".join(
        f"{'⏸️' if stopped(torrent) else '⬆️'} {short(torrent['name'])}\n{sharing(torrent)}" for torrent in done[:MOST]
    )
    if len(done) > MOST:
        text += f"\n\nAnd {len(done) - MOST} more, see qBittorrent."
    say(text, switches(done, "seed", "Share", "Stop"), message)


def switch(action, view, code, message):
    """Pauses or resumes one torrent, or all in the list, then shows the list again."""
    start = action == "go"
    mine = [t for t in qbittorrent.torrents() if finished(t) == (view == "seed")]
    chosen = [t for t in mine if (code == "all" or t["hash"] == code) and stopped(t) == start]
    if chosen:
        codes = {torrent["hash"] for torrent in chosen}
        qbittorrent("torrents/resume" if start else "torrents/pause", hashes="|".join(codes))
        log("Started:" if start else "Stopped:", ", ".join(torrent["name"] for torrent in chosen))
        # qBittorrent takes a moment, and the list should show the new state.
        for _ in range(10):
            time.sleep(0.5)
            if all(stopped(t) != start for t in qbittorrent.torrents() if t["hash"] in codes):
                break
    (show_seeding if view == "seed" else show_downloads)(message)


def limit(speed):
    return rate(speed) if speed else "no limit"


def show_status(message=None):
    server = json.loads(qbittorrent("sync/maindata"))["server_state"]
    torrents = newest_first(qbittorrent.torrents())
    loading = [t for t in torrents if not finished(t)]
    done = [t for t in torrents if finished(t)]
    shared = [t for t in done if not stopped(t)]

    paused = sum(map(stopped, loading))
    text = f"⬇️ Downloading: {len(loading)}" + (f", {paused} paused" if paused else "")
    if loading:
        text += f", at {rate(server['dl_info_speed'])}"
    for torrent in loading[:MOST]:
        now = "paused" if stopped(torrent) else rate(torrent["dlspeed"])
        text += f"\n· {label(torrent)}, {int(torrent['progress'] * 100)}%, {now}"

    text += f"\n\n⬆️ Sharing: {len(shared)} of {len(done)}"
    if shared:
        text += f", at {rate(server['up_info_speed'])}"
    for torrent in [t for t in shared if t["upspeed"] >= 10_000][:MOST]:
        text += f"\n· {label(torrent)}, {rate(torrent['upspeed'])}"

    ratio = server.get("global_ratio", "")
    text += f"\n\n{amount(server['alltime_ul'])} sent in all" + (f", ratio {ratio}." if ratio else ".")
    text += f"\n{amount(free())} free."
    slow = server["use_alt_speed_limits"]
    if slow:
        settings = json.loads(qbittorrent("app/preferences"))
        text += (
            f"\n\n🐢 Slow mode is on: {limit(settings['alt_dl_limit'])} down, "
            f"{limit(settings['alt_up_limit'])} up."
        )
    if server.get("connection_status") == "firewalled":
        text += "\n\n⚠️ qBittorrent is firewalled: others can't connect to it, so sharing is slower."
    elif server.get("connection_status") == "disconnected":
        text += "\n\n⚠️ qBittorrent has no connection."
    say(
        text,
        [
            [{"text": "Downloads", "callback_data": "downloads"}, {"text": "Seeding", "callback_data": "seeding"}],
            button("Slow mode off" if slow else "Slow mode on", "slow"),
            button("Refresh", "status"),
        ],
        message,
    )


def toggle_slow(message=None):
    qbittorrent("transfer/toggleSpeedLimitsMode")
    log("Slow mode switched")
    time.sleep(0.5)
    show_status(message)


def check_downloads():
    """Updates the progress messages and looks for stuck downloads."""
    torrents = {torrent["hash"]: torrent for torrent in qbittorrent.torrents()}
    if known - set(torrents):  # deleted, here or in qBittorrent
        scan_library()
    known.clear()
    known.update(torrents)
    before = json.dumps(watched)
    try:
        for code, message in list(watched["messages"].items()):
            update_message(code, message, torrents.get(code))
        for code in {*idle, *watched["told"]} - set(torrents):
            idle.pop(code, None)
            if code in watched["told"]:
                watched["told"].remove(code)
        for code, torrent in torrents.items():
            check_stuck(code, torrent)
    finally:
        if json.dumps(watched) != before:
            save_watched()


def progress_buttons(code, low):
    return [button("Refresh", f"progress:{code}")] + ([button("Free up space", "free")] if low else [])


def refresh(code):
    """Updates one progress message now. The finished ones have no button."""
    if message := watched["messages"].get(code):
        found = [torrent for torrent in qbittorrent.torrents() if torrent["hash"] == code]
        update_message(code, message, found[0] if found else None)
        save_watched()


def update_message(code, message, torrent):
    buttons = ()
    if not torrent:
        text = f"Removed:\n{message['name']}"
    elif torrent["progress"] >= 1:
        text = f"✅ Downloaded:\n{message['name']}\n{amount(torrent['size'])}"
    else:
        text = f"⬇️ Downloading:\n{message['name']}\n{progress(torrent)}\n\n{message['note']}"
        buttons = progress_buttons(code, message["low"])
    if shown.get(code) != text:
        try:
            say(text, buttons, message["id"])
        except urllib.error.HTTPError as error:
            if error.code != 400:
                raise
            torrent = None  # the message was deleted
        shown[code] = text
    if not torrent or torrent["progress"] >= 1:
        del watched["messages"][code]
        shown.pop(code, None)


def check_stuck(code, torrent):
    # Not while it is paused, queued or being checked.
    trying = torrent["state"] in ("downloading", "forcedDL", "stalledDL", "metaDL", "forcedMetaDL")
    # This clock stands still while the laptop sleeps.
    now = time.monotonic()
    had, since = idle.get(code, (None, now))
    if not trying or had != torrent["completed"]:
        idle[code] = (torrent["completed"], now)
        if code in watched["told"] and (had is not None or not trying):
            watched["told"].remove(code)
    elif now - since > STUCK and code not in watched["told"]:
        say(
            f"⚠️ Stuck download:\n{short(torrent['name'])}\n{int(torrent['progress'] * 100)}% done, "
            f"no data for {duration(STUCK)}.",
            [button("Remove it", f"drop:{code}"), button("Keep waiting", f"keep:{code}")],
        )
        watched["told"].append(code)
        log("Stuck:", torrent["name"])


def unfinished(code):
    torrent = next((torrent for torrent in qbittorrent.torrents() if torrent["hash"] == code), None)
    if not torrent:
        raise Problem("This download isn't in qBittorrent anymore.")
    if torrent["progress"] >= 1:
        raise Problem(f"{short(torrent['name'])} is finished by now, so I kept it.")
    return torrent


def keep(code, message):
    say(f"Still waiting for:\n{short(unfinished(code)['name'])}", message=message)


def drop(code, message):
    torrent = unfinished(code)
    say(
        f"🗑️ Remove this download?\n{torrent['name']}\n\n"
        f"This deletes the {amount(torrent['completed'])} it has so far.",
        [button("Remove", f"rm:{code}:{int(time.time())}"), button("Keep waiting", f"keep:{code}")],
        message,
    )


def remove(code, asked, message):
    if time.time() - int(asked) > CONFIRM:
        return drop(code, message)
    torrent = unfinished(code)
    log("Removing:", torrent["name"])
    qbittorrent("torrents/delete", hashes=code, deleteFiles="true")
    say(f"🗑️ Removed:\n{short(torrent['name'])}", message=message)


def wait_until_gone(files):
    for _ in range(30):
        files = [file for file in files if os.path.exists(file)]
        if not files:
            break
        time.sleep(1)
    return files


def handle(update):
    action = None
    press = update.get("callback_query")
    message = press.get("message", {}) if press else update.get("message", {})
    sender = (press or message).get("from", {})
    if str(sender.get("id")) != CHAT or str(message.get("chat", {}).get("id")) != CHAT:
        return  # somebody else who found the bot

    here = message["message_id"] if press else None
    try:
        if press:
            try:
                telegram("answerCallbackQuery", callback_query_id=press["id"])
            except urllib.error.HTTPError:
                pass  # too old, only the loading animation is affected
            action, *rest = press.get("data", "").split(":")
            if action == "list":
                show_list(here)
            elif action == "free":
                show_list()  # keeps the message it belongs to
            elif action == "downloads":
                show_downloads(here)
            elif action == "seeding":
                show_seeding(here)
            elif action == "status":
                show_status(here)
            elif action == "slow":
                toggle_slow(here)
            elif action in ("go", "halt"):
                switch(action, *rest, here)
            elif action == "film":
                choose(*rest, here)
            elif action == "take":
                take(*rest, here)
            elif action == "progress":
                refresh(*rest)
            elif action == "keep":
                keep(*rest, here)
            elif action == "drop":
                drop(*rest, here)
            elif action == "rm":
                remove(*rest, here)
            elif action == "ask":
                ask(*rest, here)
            elif action == "del":
                delete(*rest, here)
        elif "document" in message:
            add_document(message["document"])
        elif (words := message.get("text", "").split(maxsplit=1) or [""])[0].split("@")[0] == "/get":
            search(words[1] if len(words) > 1 else "")
        elif re.search(r"imdb\.com/(.+/)?title/tt\d+", message.get("text", "")):
            search(message["text"])  # a link shared from IMDb, without /get
        elif command := {
            "/delete": show_list,
            "/downloads": show_downloads,
            "/seeding": show_seeding,
            "/status": show_status,
            "/slow": toggle_slow,
        }.get(words[0].split("@")[0]):
            command()
        else:
            say(
                "/get NAME finds a film on FileList and downloads it. An IMDb link works too.\n"
                "Send me a .torrent file to download it.\n"
                "/status shows downloads and sharing at once.\n"
                "/downloads pauses or resumes downloads.\n"
                "/seeding stops or starts sharing.\n"
                "/slow turns qBittorrent's slow mode on or off.\n"
                "/delete removes a film."
            )
    except Problem as problem:
        say(f"❌ {problem}", [button("Show films", "list")] if press and action in ("ask", "del") else (), here)


def check_disk():
    space = free() / 1e9
    if SENT.exists():
        if space >= OK:
            SENT.unlink()
            log(f"{space:.1f} GB free, armed again")
    elif space < LOW:
        say(f"💾 Disk almost full\n{amount(free())} free", [button("Free up space", "free")])
        # Only now, so without a connection it tries again.
        SENT.touch()
        log(f"{space:.1f} GB free, alert sent")


def main():
    if not TOKEN or not CHAT:
        sys.exit("Telegram is not set up. Run: ./notify/telegram-setup.py")
    threading.Thread(target=default_subtitles.run, args=(log, QBittorrent().files), daemon=True).start()
    offset = 0
    ready = False
    due = 0  # when to look at the downloads again
    while True:
        try:
            check_disk()
            if not ready:
                telegram(
                    "setMyCommands",
                    commands=[
                        {"command": "get", "description": "Find a film on FileList"},
                        {"command": "status", "description": "Show downloads and sharing"},
                        {"command": "downloads", "description": "Pause or resume downloads"},
                        {"command": "seeding", "description": "Stop or start sharing"},
                        {"command": "slow", "description": "Turn slow mode on or off"},
                        {"command": "delete", "description": "Remove a film"},
                    ],
                    scope={"type": "chat", "chat_id": CHAT},
                )
                ready = True
            if time.monotonic() >= due:
                due = time.monotonic() + UPDATE
                try:
                    check_downloads()
                except Problem:
                    pass  # qBittorrent is stopped, for example
            # Waits for something to happen, shorter while there is progress to show.
            updates = telegram(
                "getUpdates",
                offset=offset,
                timeout=UPDATE if watched["messages"] else 50,
                allowed_updates=["message", "callback_query"],
            )
        except (OSError, ValueError) as error:
            log("Telegram:", error)
            time.sleep(15)
            continue
        for update in updates:
            offset = update["update_id"] + 1  # never twice, even if it fails
            try:
                handle(update)
            except Exception as error:  # one bad message shouldn't stop the bot
                log("Failed:", type(error).__name__, error)


if __name__ == "__main__":
    main()
