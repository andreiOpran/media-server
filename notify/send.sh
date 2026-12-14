#!/bin/sh
# Sends a notification through a Telegram bot: send.sh TITLE MESSAGE [PICTURE]
# Telegram can read the messages, so leave out addresses and file paths.
if [ -z "${TELEGRAM_TOKEN:-}" ] || [ -z "${TELEGRAM_CHAT_ID:-}" ]; then
  echo "Telegram is not set up. Run: ./notify/telegram-setup.py" >&2
  exit 1
fi

text="$1
$2"
bold="[{\"type\":\"bold\",\"offset\":0,\"length\":${#1}}]" # the title

# The address contains the token, so it goes in through stdin: arguments are
# visible in the process list.
telegram() {
  method=$1
  shift
  printf 'url = "https://api.telegram.org/bot%s/%s"\n' "$TELEGRAM_TOKEN" "$method" |
    curl -K - -fsS -o /dev/null --max-time 30 --retry 5 --retry-delay 10 --retry-all-errors \
      --form-string "chat_id=$TELEGRAM_CHAT_ID" "$@"
}

if [ -n "${3:-}" ]; then
  telegram sendPhoto -F "photo=@$3" \
    --form-string "caption=$text" --form-string "caption_entities=$bold" && exit
  echo "The picture couldn't be sent, trying without it" >&2
fi
telegram sendMessage --form-string "text=$text" --form-string "entities=$bold" \
  --form-string 'link_preview_options={"is_disabled":true}'
