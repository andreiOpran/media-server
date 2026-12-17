#!/bin/sh
# qBittorrent runs this when a torrent finishes, with the torrent's name and
# where its files are. Repairs the subtitles, has Jellyfin scan its library, then
# sends a notification.

# Some.Film.1988.1080p.BluRay.x265-GROUP becomes Some Film (1988), and
# Some.Show.S01E02.1080p.WEB becomes Some Show S01E02. Takes the last year, so
# Blade.Runner.2049.2017 works. Any other name is sent as it is.
name=$(printf '%s' "$1" | tr '\n\r._' '    ' | sed -nE '
  s/ +/ /g
  s/^ //
  # Forgets the changes above, so "t" only looks at the next one.
  t show
  :show
  s/^(.+ [Ss][0-9]{2}([Ee][0-9]{2,3})*)( .*)?$/\1/
  t found
  s/^(.*[^ ([]) ?[ ([]((19|20)[0-9]{2})([]) ].*)?$/\1 (\2)/
  t found
  d
  :found
  p
')
name=${name:-${1:-Unknown torrent}}

# The key goes in through stdin: arguments are visible in the process list.
jellyfin() {
  path=$1
  shift
  printf 'Authorization: MediaBrowser Token="%s"\n' "${JELLYFIN_KEY:-}" |
    curl -fsS --max-time 20 -H @- "$@" "http://localhost:8096$path"
}

[ -z "${2:-}" ] || "$(dirname "$0")/fix-subtitles.py" "$2"

# Without this, Jellyfin only looks at new files after a minute.
jellyfin /Library/Refresh -X POST || echo "Jellyfin couldn't be told to scan its library" >&2

# Waits for Jellyfin to find the film and its poster, for 4 minutes at most.
poster=$(mktemp)
trap 'rm -f "$poster"' EXIT
picture=
tries=0
while [ -n "${2:-}" ] && [ $tries -lt 80 ]; do
  # "ID of the film or series", then "Film (year)" for films. Nothing if the
  # torrent has several: then there is no single poster that fits.
  found=$(jellyfin "/Items?Recursive=true&IncludeItemTypes=Movie,Episode&Fields=MediaSources" 2>/dev/null | jq -r --arg path "$2" '
    [.Items[]
      | select(any(.MediaSources[]?.Path // empty; . == $path or startswith($path + "/")))
      | if .Type == "Movie"
        then [.Id, .Name + (if .ProductionYear then " (\(.ProductionYear))" else "" end)]
        else [.SeriesId // .Id, ""] end]
    | unique | select(length == 1) | .[0][]')
  if [ -n "$found" ] && jellyfin "/Items/$(echo "$found" | head -1)/Images/Primary?maxWidth=800&format=Jpg" \
    -o "$poster" 2>/dev/null; then
    picture=$poster
    title=$(echo "$found" | sed -n 2p)
    name=${title:-$name}
    break
  fi
  tries=$((tries + 1))
  sleep 3
done

free=$(df -Pk /srv/media | awk 'NR == 2 {
  size = $4 * 1024
  if (size >= 999.5e6) printf "%.1f GB", size / 1e9
  else printf "%.0f MB", size / 1e6
}')
"$(dirname "$0")/send.sh" "✅ Download finished" "$name
${free:-Unknown space} free" "$picture"
