#!/usr/bin/env python3
"""Makes Romanian and English subtitle files readable for Jellyfin.

Downloads often come with Film.srt: no language in the name, and in an old
encoding that turns ă, ș and ț into question marks. This adds a copy next to
it, Film.ro.srt, in UTF-8. The original stays as it is, because the torrent
still shares it.

Usage: fix-subtitles.py FILE_OR_FOLDER...
"""
import re
import sys
from pathlib import Path

VIDEOS = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".ts", ".webm"}
# Common words that the other language doesn't have.
WORDS = {
    "ro": {"nu", "că", "ca", "să", "sa", "și", "şi", "si", "este", "sunt", "pe", "mai", "ce", "din", "asta", "pentru", "cu"},
    "en": {"the", "you", "and", "that", "what", "is", "it", "this", "have", "are", "not", "with", "for", "was"},
}
LABELLED = re.compile(r"\.[a-z]{2,3}(-[a-z]{2,4})?(\.(forced|sdh|cc|hi|default))*$", re.I)


def read(path):
    data = path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1250", errors="replace")  # Central European Windows


def language(text):
    """"ro", "en", or None when it isn't clear."""
    words = re.findall(r"[^\W\d_]+", text.lower())  # without the timestamps
    share = {name: sum(word in common for word in words) / max(len(words), 1) for name, common in WORDS.items()}
    best, other = sorted(share, key=share.get, reverse=True)
    return best if share[best] > 0.08 and share[best] > 3 * share[other] else None


def video_for(subtitle):
    """The video a subtitle belongs to, also from a folder such as Subs."""
    for folder in (subtitle.parent, subtitle.parent.parent):
        videos = [file for file in folder.iterdir() if file.suffix.lower() in VIDEOS]
        for video in videos:
            if subtitle.stem.startswith(video.stem):
                return video
        if videos:
            return videos[0] if len(videos) == 1 else None
    return None


def fix(subtitle):
    if LABELLED.search(subtitle.stem):
        return
    text = read(subtitle)
    found = language(text)
    video = video_for(subtitle)
    if not found or not video:
        return
    target = video.with_name(f"{video.stem}.{found}.srt")
    if not target.exists():
        target.write_text(text, encoding="utf-8", newline="")
        print(f"Added {target.name}")


for name in sys.argv[1:]:
    start = Path(name)
    for file in sorted(start.rglob("*")) if start.is_dir() else [start]:
        if file.suffix.lower() == ".srt" and file.is_file():
            try:
                fix(file)
            except OSError as error:
                print(f"Subtitles: {error}", file=sys.stderr)
