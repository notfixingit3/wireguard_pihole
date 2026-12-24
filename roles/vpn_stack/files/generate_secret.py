#!/usr/bin/env python3
"""Atomically generate a 32-character alphanumeric secret file with mode 0600."""

import os
import secrets
import string
import sys


def main() -> None:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <dest-secret-path>", file=sys.stderr)
        sys.exit(2)

    dest_path = sys.argv[1]
    alphabet = string.ascii_letters + string.digits
    password = "".join(secrets.choice(alphabet) for _ in range(32))

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        fd = os.open(dest_path, flags, 0o600)
    except FileExistsError:
        return

    try:
        os.fchmod(fd, 0o600)
        os.write(fd, (password + "\n").encode("utf-8"))
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
