#!/usr/bin/env python3
"""Inspect wg-easy v15 SQLite setup state and configured ListenPort (read-only).

Outputs JSON: {"db_exists": bool, "initialized": bool, "port": int | null}
Never falls back to initialized=false on SQLite errors (e.g. locked/corrupt DB
or WAL-mode DB missing -shm while container is stopped).
"""

import json
import os
import sqlite3
import sys
from urllib.parse import quote


def inspect_db(db_path: str) -> dict:
    if not os.path.exists(db_path):
        return {"db_exists": False, "initialized": False, "port": None}

    res = {"db_exists": True, "initialized": False, "port": None}
    con = None
    try:
        uri_path = quote(os.path.abspath(db_path))
        con = sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True, timeout=5.0)
        cur = con.cursor()
        tables = {
            row[0]
            for row in cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "general_table" in tables and "users_table" in tables:
            step = cur.execute(
                "SELECT setup_step FROM general_table LIMIT 1"
            ).fetchone()
            users = cur.execute("SELECT COUNT(*) FROM users_table").fetchone()
            if (
                step is not None
                and isinstance(step[0], int)
                and not isinstance(step[0], bool)
                and step[0] == 0
                and users is not None
                and isinstance(users[0], int)
                and users[0] > 0
            ):
                res["initialized"] = True
        if "interfaces_table" in tables:
            iface = cur.execute(
                "SELECT port FROM interfaces_table LIMIT 1"
            ).fetchone()
            if iface is not None:
                res["port"] = iface[0]
    except (sqlite3.Error, OSError) as exc:
        print(
            f"ERROR: Could not read wg-easy database at '{db_path}': {exc}. "
            "Refusing to assume the database is uninitialized. "
            "If wg-easy is stopped in WAL mode without a -shm file or the DB is locked, "
            "start wg-easy cleanly (docker compose up -d wg-easy) or inspect/checkpoint "
            "the SQLite database before re-running Ansible.",
            file=sys.stderr,
        )
        sys.exit(1)
    finally:
        if con is not None:
            con.close()

    return res


def main() -> None:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <path-to-wg-easy.db>", file=sys.stderr)
        sys.exit(2)
    print(json.dumps(inspect_db(sys.argv[1])))


if __name__ == "__main__":
    main()
