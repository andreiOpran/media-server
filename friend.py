#!/usr/bin/env python3
"""Gives friends access to Jellyfin, and nothing else.

  media friend rules         the Tailscale rules to set once, before sharing
  media friend add NAME      creates an account and prints a message to send
  media friend list          who has an account
  media friend remove NAME   deletes the account
"""
import json
import re
import secrets
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

JELLYFIN = "http://127.0.0.1:8096"
ENV = Path(__file__).resolve().parent / ".env"

# Friends can only watch. Without the last one they could guess passwords forever.
POLICY = {
    "IsAdministrator": False,
    "IsHidden": True,
    "EnableContentDeletion": False,
    "EnableContentDeletionFromFolders": [],
    "EnableContentDownloading": False,
    "EnableCollectionManagement": False,
    "EnableSubtitleManagement": False,
    "EnableLyricManagement": False,
    "EnableLiveTvManagement": False,
    "EnableRemoteControlOfOtherUsers": False,
    "EnableSharedDeviceControl": False,
    "EnablePublicSharing": False,
    "EnableSyncTranscoding": False,
    "EnableMediaConversion": False,
    "LoginAttemptsBeforeLockout": 10,
}


def key():
    found = re.search(r"^HOMEPAGE_VAR_JELLYFIN_KEY='?([^'\n]+)", ENV.read_text(), re.M)
    return found[1] if found else sys.exit("HOMEPAGE_VAR_JELLYFIN_KEY is not set in .env")


def jellyfin(method, path, body=None):
    request = urllib.request.Request(
        JELLYFIN + path,
        None if body is None else json.dumps(body).encode(),
        {"Authorization": f'MediaBrowser Token="{key()}"', "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            text = answer.read()
    except urllib.error.HTTPError as error:
        sys.exit(f"Jellyfin refused this: {error.code} {error.read().decode(errors='replace')[:200]}")
    except OSError:
        sys.exit("Jellyfin doesn't answer. Is it running? Try: media start")
    return json.loads(text) if text else None


def tailscale():
    """This machine's full name and address in Tailscale."""
    try:
        status = subprocess.run(["tailscale", "status", "--json"], capture_output=True, check=True)
        this = json.loads(status.stdout)["Self"]
        return this["DNSName"].rstrip("."), this["TailscaleIPs"][0]
    except (OSError, subprocess.CalledProcessError, KeyError, IndexError, TypeError):
        sys.exit("Tailscale doesn't answer. Is it running? Try: tailscale status")


def find(name):
    return next((user for user in jellyfin("GET", "/Users") if user["Name"].lower() == name.lower()), None)


def rules():
    _, address = tailscale()
    print(f"""Set this once, BEFORE you share. Without it, a friend can reach everything on
this machine: dashboard, qBittorrent, SSH and your other projects.

1. Open https://login.tailscale.com/admin/acls/file
2. Look for a rule with "src": ["*"]. It lets everyone in, friends too.
   Replace that rule with these two. Keep the rest of the file.

    "grants": [
      // Your own devices can reach everything.
      {{"src": ["autogroup:member"], "dst": ["*"], "ip": ["*"]}},
      // Friends can only reach Jellyfin.
      {{"src": ["autogroup:shared"], "dst": ["{address}"], "ip": ["tcp:8096"]}},
    ],

   If your file has "acls" instead of "grants", remove the "src": ["*"] rule
   there and add the "grants" part next to it.
3. Save, then check that your phone still opens the dashboard.""")


def add(name):
    if find(name):
        sys.exit(f"{name} already has an account.")
    host, _ = tailscale()
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"  # nothing that looks alike
    password = "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4))

    user = jellyfin("POST", "/Users/New", {"Name": name, "Password": password})
    done = False
    try:
        jellyfin("POST", f"/Users/{user['Id']}/Policy", {**user["Policy"], **POLICY})
        policy = jellyfin("GET", f"/Users/{user['Id']}")["Policy"]
        done = all(policy.get(name) == value for name, value in POLICY.items())
    finally:
        if not done:  # never leave an account that can do more than watch
            jellyfin("DELETE", f"/Users/{user['Id']}")
    if not done:
        sys.exit("Jellyfin didn't accept the limits for this account, so it was deleted again.")

    print(f"""{name} now has a Jellyfin account that can only watch.

Next, share this machine in Tailscale. Not done the rules yet? First run: media friend rules
  1. Open https://login.tailscale.com/admin/machines
  2. Find {host.split('.')[0]}, open its menu on the right, and choose Share.
  3. Copy the invite link. Leave "Reusable link" off.

Send {name} this message with the link. The password is only shown now:
----------------------------------------------------------------
Hi {name}! You can watch my films now.

1. Install Tailscale and sign in: https://tailscale.com/download
2. Open this invite: PASTE THE LINK HERE
3. Install the Jellyfin app, or use a browser.
4. Server: http://{host}:8096
   User: {name}
   Password: {password}

Tailscale has to be on while you watch.
----------------------------------------------------------------

When {name} is connected, ask them to open http://{host}:18000
It must NOT load. If it does, the rules are missing.""")


def list_friends():
    friends = [user for user in jellyfin("GET", "/Users") if not user["Policy"]["IsAdministrator"]]
    for user in friends:
        seen = (user.get("LastActivityDate") or "")[:10]
        locked = ", locked after too many wrong passwords" if user["Policy"]["IsDisabled"] else ""
        print(f"{user['Name']}: {f'last seen {seen}' if seen else 'never signed in'}{locked}")
    if not friends:
        print("No friends have an account yet.")


def remove(name):
    user = find(name)
    if not user:
        sys.exit(f"{name} has no account.")
    if user["Policy"]["IsAdministrator"]:
        sys.exit(f"{user['Name']} is an administrator, so this doesn't delete the account.")
    if input(f"Delete the account of {user['Name']} and what they watched? [y/N] ").lower() != "y":
        sys.exit("Nothing was changed.")
    jellyfin("DELETE", f"/Users/{user['Id']}")
    print(f"""{user['Name']} can't sign in to Jellyfin anymore.
Stop sharing too: https://login.tailscale.com/admin/machines > Share > Revoke invite""")


def main():
    match sys.argv[1:]:
        case ["rules"]:
            rules()
        case ["add", name] if re.fullmatch(r"\w[\w .-]{0,30}", name):
            add(name)
        case ["add", _]:
            sys.exit("Use only letters, numbers, spaces, dots and dashes in the name.")
        case ["list"]:
            list_friends()
        case ["remove", name]:
            remove(name)
        case _:
            sys.exit(__doc__.strip())


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped.")
