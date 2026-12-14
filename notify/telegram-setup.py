#!/usr/bin/env python3
"""Connects the notifications to a Telegram bot.

Asks for the bot's token, finds your chat with the bot, saves both in .env,
restarts the containers that use the bot, and sends a test.
"""
import getpass
import json
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.telegram.org"
ROOT = Path(__file__).resolve().parent.parent
WAIT = 600  # seconds to wait for your message


def call(token, method, **params):
    data = urllib.parse.urlencode(params).encode()
    try:
        with urllib.request.urlopen(f"{API}/bot{token}/{method}", data, timeout=40) as answer:
            return json.load(answer)["result"]
    except urllib.error.HTTPError as error:
        if error.code in (401, 404):
            sys.exit("Telegram doesn't know this token. Copy it again from @BotFather.")
        sys.exit(f"Telegram answered with error {error.code}. Nothing was changed.")
    except OSError:
        # Without the details: they could contain the token.
        sys.exit("Can't reach Telegram. Nothing was changed.")


def find_chat(token, code):
    """Waits for the code, so nobody else who finds the bot gets the messages."""
    offset = 0
    end = time.monotonic() + WAIT
    while time.monotonic() < end:
        for update in call(token, "getUpdates", offset=offset, timeout=25):
            offset = update["update_id"] + 1
            message = update.get("message", {})
            chat = message.get("chat", {})
            if chat.get("type") == "private" and code in message.get("text", "").split():
                call(token, "getUpdates", offset=offset)  # marks it as read
                return chat["id"]
    sys.exit("No message arrived. Nothing was changed, run this again.")


def save(values):
    env = ROOT / ".env"
    lines = env.read_text().splitlines()
    for name, value in values.items():
        line = f"{name}='{value}'"
        for i, old in enumerate(lines):
            if old.startswith(f"{name}="):
                lines[i] = line
                break
        else:
            lines.append(line)
    env.write_text("\n".join(lines) + "\n")


def main():
    print("In Telegram, send /newbot to @BotFather and follow the steps. It gives you a token.")
    token = getpass.getpass("Paste the token here (it stays invisible): ").strip()
    if not re.fullmatch(r"\d+:[\w-]{30,}", token, re.ASCII):
        sys.exit("That doesn't look like a token. It looks like 123456789:AAExample...")

    bot = call(token, "getMe")["username"]
    code = f"{secrets.randbelow(10**6):06}"
    print(f"\nFound your bot. Now open @{bot} in Telegram, press Start and send it: {code}")
    print("Waiting for your message...")
    # Only one program at a time can read the bot's messages.
    subprocess.run([ROOT / "media.sh", "stop", "telegram-bot"], check=True, capture_output=True)
    try:
        chat = find_chat(token, code)
        save({"TELEGRAM_TOKEN": token, "TELEGRAM_CHAT_ID": chat})
        print("Connected. Restarting the containers that use the bot...")
    finally:
        subprocess.run([ROOT / "media.sh", "start", "qbittorrent", "telegram-bot"], check=True)
    subprocess.run(
        ["docker", "exec", "qbittorrent", "/notify/send.sh", "Notifications work", "From your media server"],
        check=True,
    )
    print("Done. A test message should be in your Telegram now.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
    except subprocess.CalledProcessError:
        sys.exit("Saved in .env, but the last step failed. See the message above.")
