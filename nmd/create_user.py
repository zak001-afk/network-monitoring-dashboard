"""Create a dashboard user from the command line.

    python -m nmd.create_user alice --role admin

The password is typed in a hidden prompt, so it never appears in your shell history.
There is deliberately no default account.
"""
import argparse
import getpass
import sqlite3
import sys

from . import db
from .config import load_settings
from .security import PasswordTooWeak, hash_password


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Create a dashboard user.")
    parser.add_argument("username")
    parser.add_argument("--role", choices=["admin", "viewer"], default="viewer")
    args = parser.parse_args(argv)

    username = args.username.strip()
    if not username or len(username) > 64:
        print("Username must be 1 to 64 characters.", file=sys.stderr)
        return 2

    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match.", file=sys.stderr)
        return 2
    try:
        password_hash = hash_password(password)
    except PasswordTooWeak as exc:
        print(exc, file=sys.stderr)
        return 2

    settings = load_settings()
    db.init_db(settings.db_path)
    conn = db.connect(settings.db_path)
    try:
        db.add_user(conn, username, password_hash, args.role)
    except sqlite3.IntegrityError:
        print(f"User {username!r} already exists.", file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(f"Created {args.role} user {username!r}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
