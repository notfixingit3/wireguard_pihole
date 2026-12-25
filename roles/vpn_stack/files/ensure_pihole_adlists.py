#!/usr/bin/env python3
"""Additively ensure Pi-hole v6 blocklists exist via the authenticated REST API.

Usage: ensure_pihole_adlists.py BASE_URL URL [URL ...] [--reenable] [--comment TEXT]
The API password is read from the PIHOLE_API_PASSWORD environment variable (never argv).

Behaviour (never destructive; gravity.db is only modified by Pi-hole itself):
  * URL missing            -> added (enabled)
  * URL present, enabled   -> untouched
  * URL present, disabled  -> left disabled (user choice) unless --reenable is given
  * Lists not named on the command line are never touched.
Prints one JSON object: {"added": [...], "enabled": [...], "present": [...], "disabled_kept": [...]}.
Exits non-zero if the API is unreachable/unauthenticated after retries.
The API password is never printed: all error output is scrubbed of it (defense in
depth, in case an API error body ever echoes the submitted password back).
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ATTEMPTS = 30
DELAY = 3.0


def redact(text, secret):
    """Scrub the API password from text before it can reach stdout/stderr."""
    return text.replace(secret, "***REDACTED***") if secret else text


def api(base, method, path, sid=None, body=None):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if sid:
        headers["X-FTL-SID"] = sid
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read()
    return json.loads(raw) if raw else {}


def login(base, password):
    last = None
    rejected = 0
    for _ in range(ATTEMPTS):
        try:
            res = api(base, "POST", "/api/auth", body={"password": password})
            sid = (res.get("session") or {}).get("sid")
            if sid:
                return sid
            last = "authentication rejected (check pihole_api_password)"
        except urllib.error.HTTPError as exc:
            last = f"HTTP {exc.code} from /api/auth"
            if exc.code == 401:
                # A wrong password will not fix itself; give startup a short grace period only.
                rejected += 1
                if rejected >= 3:
                    break
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = str(exc)
        time.sleep(DELAY)
    print(f"ERROR: Pi-hole API not ready: {redact(str(last), password)}", file=sys.stderr)
    sys.exit(2)


def main(argv):
    reenable = "--reenable" in argv
    comment = "Managed by Ansible (wireguard_pihole)"
    args = [a for a in argv[1:] if a != "--reenable"]
    if "--comment" in args:
        i = args.index("--comment")
        comment = args[i + 1]
        del args[i:i + 2]
    if len(args) < 1:
        print(__doc__, file=sys.stderr)
        return 64
    base = args[0].rstrip("/")
    wanted = args[1:]
    password = os.environ.get("PIHOLE_API_PASSWORD", "")
    if not password:
        print("ERROR: PIHOLE_API_PASSWORD is not set", file=sys.stderr)
        return 64

    sid = login(base, password)
    result = {"added": [], "enabled": [], "present": [], "disabled_kept": []}
    try:
        existing = {
            item["address"]: item
            for item in api(base, "GET", "/api/lists?type=block", sid).get("lists", [])
        }
        for url in wanted:
            item = existing.get(url)
            if item is None:
                api(base, "POST", "/api/lists?type=block", sid,
                    {"address": url, "type": "block", "comment": comment,
                     "groups": [0], "enabled": True})
                result["added"].append(url)
            elif item.get("enabled"):
                result["present"].append(url)
            elif reenable:
                api(base, "PUT", "/api/lists/" + urllib.parse.quote(url, safe="") + "?type=block", sid,
                    {"type": "block", "comment": item.get("comment"),
                     "groups": item.get("groups", [0]), "enabled": True})
                result["enabled"].append(url)
            else:
                result["disabled_kept"].append(url)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        print(f"ERROR: Pi-hole API {exc.code} on {exc.url.split('?')[0]}: {redact(detail, password)}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
        print(f"ERROR: Pi-hole API request failed: {redact(repr(exc), password)}", file=sys.stderr)
        return 1
    finally:
        try:
            api(base, "DELETE", "/api/auth", sid)
        except (urllib.error.URLError, OSError, ValueError):
            pass
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
