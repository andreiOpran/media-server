#!/usr/bin/env bash
# Keep VueTorrent clear of the iPhone status bar when it runs from the home
# screen. Upstream only leaves half of the safe area free. Run this again after
# every VueTorrent update; repeating it is harmless.
#
# Usage: ./patch-vuetorrent.sh [VUETORRENT_DIR]
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

dir=${1:-qbittorrent/vuetorrent}
file=$dir/public/index.html
marker='id="ios-status-bar-fix"'
old='padding-top: calc(env(safe-area-inset-top) * 0.5)'
new='padding-top: var(--ios-top)'

# Full inset + 8px. The min() keeps it at 0 where there is no inset (desktop).
# .ios-padding is the fixed top bar and the menu; #app pads the page below them,
# so they must match. .ios-margin is the title bar of dialogs, which only touches
# the status bar when the dialog is fullscreen.
style='<style id="ios-status-bar-fix">
      :root { --ios-top: min(env(safe-area-inset-top) * 2, env(safe-area-inset-top) + 8px) }
      html .ios-padding { padding-top: var(--ios-top) }
      html .v-dialog--fullscreen .ios-margin { margin-top: var(--ios-top) }
    </style>'

html=$(cat "$file")

if [[ $html == *"$marker"* ]]; then
  echo "Already patched: $file"
  exit 0
fi
if [[ $html != *"$old"* || $html != *"</head>"* ]]; then
  echo "Not patched: $file no longer looks as expected. VueTorrent may have changed or fixed this." >&2
  exit 1
fi

mkdir -p backups
backup=backups/vuetorrent-index-$(cat "$dir/version.txt" 2>/dev/null || echo unknown)-$(date +%F_%H%M%S).html
cp -p "$file" "$backup"

html=${html/"$old"/"$new"}
html=${html/"</head>"/"$style</head>"}
printf '%s\n' "$html" > "$file"
echo "Patched: $file (original saved as $backup)"
