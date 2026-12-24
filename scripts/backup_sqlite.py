#!/usr/bin/env python3
"""Create a consistent SQLite online backup of a database file with mode 0600."""

import os
import sqlite3
import sys


def backup_sqlite(src_path: str, dst_path: str) -> None:
    if not os.path.exists(src_path):
        print(f"ERROR: Source SQLite database '{src_path}' does not exist.", file=sys.stderr)
        sys.exit(1)

    src_con = None
    dst_con = None
    try:
        src_con = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=10.0)
        dst_con = sqlite3.connect(dst_path)
        src_con.backup(dst_con)
    except (sqlite3.Error, OSError) as exc:
        print(
            f"ERROR: Failed to back up SQLite database '{src_path}' to '{dst_path}': {exc}. "
            "If Pi-hole is stopped in WAL mode without a -shm file or the DB is busy, "
            "run playbooks/migrate_backup.yml with '-e legacy_stop_services=true' or export "
            "via Pi-hole Teleporter first.",
            file=sys.stderr,
        )
        if dst_con is not None:
            dst_con.close()
            dst_con = None
        if os.path.exists(dst_path):
            try:
                os.remove(dst_path)
            except OSError:
                pass
        sys.exit(1)
    finally:
        if dst_con is not None:
            dst_con.close()
        if src_con is not None:
            src_con.close()

    os.chmod(dst_path, 0o600)


def main() -> None:
    if len(sys.argv) != 3:
        print(f"Usage: {sys.argv[0]} <src-db> <dst-db>", file=sys.stderr)
        sys.exit(2)
    backup_sqlite(sys.argv[1], sys.argv[2])


if __name__ == "__main__":
    main()
