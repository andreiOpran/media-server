"""Makes each film start with the right subtitles in Jellyfin.

Jellyfin knows one subtitle language for all films. Here it depends on what is
spoken: English films get English subtitles, Romanian films Romanian ones, and
all others Romanian, or else English.

Jellyfin always starts with a subtitle file marked as default. So this copies
the right subtitles, often from inside the video, to Film.en.default.srt.
It also names the ones that Jellyfin downloaded Film.OpenSubtitles.eng.srt,
because Jellyfin shows such a word in its list of subtitles.

bot.py runs this all the time, because subtitles can also arrive later.
"""
import json
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

WANTED = {"eng": ["eng"], "ron": ["ron"]}  # spoken language: subtitles, best first
OTHERWISE = ["ron", "eng"]
EVERY = 60  # seconds

JELLYFIN = "http://127.0.0.1:8096"
MEDIA = "/srv/media/"
MADE = Path("/state/default-subtitles.json")  # files made here, the only ones it may remove
CODES = {"en": "eng", "eng": "eng", "ro": "ron", "rum": "ron", "ron": "ron"}
SHORT = {"eng": "en", "ron": "ro"}
LABEL = "OpenSubtitles"

failed = set()  # not again until a restart: reading a whole film takes a while


def jellyfin(path, method="GET", **params):
    request = urllib.request.Request(
        f"{JELLYFIN}{path}?{urllib.parse.urlencode(params)}",
        headers={"Authorization": f'MediaBrowser Token="{os.environ["JELLYFIN_KEY"]}"'},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=600) as answer:
        return answer.read()


def spoken(item, streams):
    audio = [stream for stream in streams if stream["Type"] == "Audio"]
    audio.sort(key=lambda stream: not stream.get("IsDefault"))
    language = audio[0].get("Language") if audio else None
    if language in (None, "", "und"):
        language = item.get("OriginalLanguage")
    return CODES.get(language, language)


def downloaded(stream):
    return LABEL.lower() in (stream.get("Title") or "").lower()


def label(video, streams, torrent_files):
    """Renames what Jellyfin downloaded. Returns whether files changed."""
    # Jellyfin saves them as Film.eng.srt, Film.eng.sdh.srt or Film.eng.0.srt.
    name = re.compile(re.escape(video.stem) + r"(\.[a-z]{3}(\.forced)?(\.sdh)?)(\.\d+)?(\.[a-z]+)")
    found = {}
    for stream in streams:
        if stream["Type"] == "Subtitle" and stream.get("IsExternal"):
            file = Path(stream["Path"])
            if (match := name.fullmatch(file.name)) and file.exists():
                found[file] = match
    if not found:
        return False
    torrents = torrent_files()  # these must keep their names
    changed = False
    for file, match in found.items():
        if str(file) in torrents:
            continue
        number = 1
        while True:
            word = LABEL if number == 1 else f"{LABEL} {number}"
            target = file.with_name(f"{video.stem}.{word}{match[1]}{match[5]}")
            if not target.exists():
                break
            number += 1
        file.rename(target)
        changed = True
    return changed


def usable(streams, languages, own):
    """Each language that has subtitles, with the best ones first."""
    def title(stream):
        return f"{stream.get('Title') or ''} {stream.get('DisplayTitle') or ''}".lower()

    for language in languages:
        found = [
            stream for stream in streams
            if stream["Type"] == "Subtitle"
            and CODES.get(stream.get("Language")) == language
            and stream.get("IsTextSubtitleStream")
            and not stream.get("IsForced")
            and not re.search(r"forced|commentary", title(stream))
            and stream.get("Path") not in own
            # Just renamed, and Jellyfin hasn't noticed yet.
            and not (stream.get("IsExternal") and not Path(stream["Path"]).exists())
        ]
        # Those for the deaf also describe sounds, so only without others. Those
        # that came with the film fit it best.
        found.sort(key=lambda s: (
            bool(s.get("IsHearingImpaired") or re.search(r"\b(sdh|cc|hi)\b", title(s))),
            downloaded(s),
        ))
        if found:
            yield language, found


def download(item, source, stream, log):
    attempt = (source["Path"], stream.get("Language"), stream["Index"])
    if attempt in failed:
        return None
    failed.add(attempt)
    path = f"/Videos/{item['Id']}/{source['Id']}/Subtitles/{stream['Index']}/0/Stream.srt"
    text = jellyfin(path).decode("utf-8-sig", "replace")
    if "-->" not in text or "\ufffd" in text:  # empty, or letters were lost
        log(f"Subtitles: can't use number {stream['Index']} of {Path(source['Path']).name}")
        return None
    failed.discard(attempt)
    return text


def save(text, target, video, made):
    temporary = target.with_suffix(".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(target)
    # Better ones arrived, such as Romanian after English.
    for old in [path for path in made if Path(path).parent == video.parent and Path(path).name.startswith(video.stem + ".")]:
        Path(old).unlink(missing_ok=True)
        made.remove(old)
    made.append(str(target))
    MADE.write_text(json.dumps(made))


def check(item, source, made, log, torrent_files):
    """Returns whether files changed."""
    video = Path(source["Path"])
    streams = source["MediaStreams"]
    if not str(video).startswith(MEDIA) or not video.exists():
        return False
    if label(video, streams, torrent_files):
        return True  # goes on in the next round, when Jellyfin knows the new names
    language = spoken(item, streams)
    if not language:
        return False
    for chosen, subtitles in usable(streams, WANTED.get(language, OTHERWISE), made):
        ending = f"{SHORT[chosen]}.default.srt"
        own = video.with_name(f"{video.stem}.{ending}")
        labelled = video.with_name(f"{video.stem}.{LABEL}.{ending}")
        if own.exists() or labelled.exists():
            return False
        for stream in subtitles:
            if text := download(item, source, stream, log):
                target = labelled if downloaded(stream) else own
                save(text, target, video, made)
                log(f"Subtitles: added {target.name}")
                return True
    return False


def check_all(log, torrent_files):
    try:
        made = json.loads(MADE.read_text())
    except (OSError, ValueError):
        made = []
    made = [path for path in made if Path(path).exists()]
    # New files change the numbers of the subtitles, so not while it plays.
    playing = {session.get("NowPlayingItem", {}).get("Id") for session in json.loads(jellyfin("/Sessions"))}
    items = json.loads(jellyfin(
        "/Items", recursive="true", includeItemTypes="Movie,Episode", fields="MediaSources,OriginalLanguage",
    ))["Items"]
    changed = False
    for item in items:
        if item["Id"] in playing:
            continue
        for source in item.get("MediaSources", []):
            try:
                changed |= check(item, source, made, log, torrent_files)
            except OSError as error:
                log(f"Subtitles: {item['Name']}: {error}")
    if changed:
        jellyfin("/Library/Refresh", "POST")


def run(log, torrent_files):
    while True:
        try:
            check_all(log, torrent_files)
        except Exception as error:  # Jellyfin is stopped or starting, for example
            log("Subtitles:", type(error).__name__, error)
        time.sleep(EVERY)
