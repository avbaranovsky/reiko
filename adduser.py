#!/usr/bin/env python3
import argparse
import re
import sys
import sqlite3

from db import init_db, upsert_user


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CLI utility to register or update users in Reiko database."
    )
    parser.add_argument("name", help="User name")
    parser.add_argument("dial_string", help="Dial string for outbound calls")
    parser.add_argument("telegram_id", type=int, help="Telegram user ID (integer)")
    parser.add_argument(
        "--dtmf",
        type=str,
        default=None,
        help="4-digit personal DTMF PIN code (0000-9999)",
    )
    parser.add_argument(
        "--db",
        type=str,
        default=None,
        help="Path to SQLite database file (optional)",
    )

    args = parser.parse_args()

    # Validation: name and dial_string non-empty after strip
    name_clean = args.name.strip()
    dial_clean = args.dial_string.strip()

    if not name_clean:
        sys.stderr.write("Error: Name cannot be empty.\n")
        sys.exit(1)

    if not dial_clean:
        sys.stderr.write("Error: Dial string cannot be empty.\n")
        sys.exit(1)

    # Validation: dtmf if provided must be exactly 4 digits
    if args.dtmf is not None:
        if not re.match(r"^\d{4}$", args.dtmf):
            sys.stderr.write("Error: --dtmf must consist of exactly 4 digits (0000-9999).\n")
            sys.exit(1)

    try:
        init_db(args.db)
        user = upsert_user(
            name=name_clean,
            dial_string=dial_clean,
            telegram_id=args.telegram_id,
            dtmf_code=args.dtmf,
            db_path=args.db,
        )
    except sqlite3.IntegrityError as e:
        sys.stderr.write(f"Database Integrity Error: {e}\n")
        sys.exit(1)
    except Exception as e:
        sys.stderr.write(f"Error: {e}\n")
        sys.exit(1)

    # Output confirmation to stdout
    print("User successfully saved:")
    print(f"  ID:          {user['id']}")
    print(f"  Name:        {user['name']}")
    print(f"  Telegram ID: {user['telegram_id']}")
    print(f"  Dial String: {user['dial_string']}")
    print(f"  DTMF Code:   {user['dtmf_code']}")


if __name__ == "__main__":
    main()
