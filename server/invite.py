"""Manage guest phone access in an initialized server data directory."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import secrets
import sqlite3

from server import INVITE_ALPHABET, INVITE_LENGTH, INVITE_SECONDS, digest, now


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    commands = parser.add_subparsers(dest="command")
    add = commands.add_parser("create", help="Create a seven-day invitation")
    add.add_argument("name")
    commands.add_parser("list", help="List guest phones and pending invitations")
    revoke = commands.add_parser("revoke", help="Revoke a guest phone or pending invitation")
    revoke.add_argument("id")
    args = parser.parse_args()
    if not args.command:
        parser.error("Specify create, list or revoke")
    if args.command == "create" and not args.name.strip():
        parser.error("A nonempty name is required")

    uri = (args.data / "jobs.sqlite").resolve().as_uri() + "?mode=rw"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db, db:
            if args.command == "create":
                code = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(INVITE_LENGTH))
                db.execute("INSERT INTO phones(id,name,invite_hash,expires) VALUES(?,?,?,?)",
                           (secrets.token_hex(16), args.name.strip(), digest(code.encode()),
                            now() + INVITE_SECONDS))
            elif args.command == "list":
                for phone_id, name, status, expires in db.execute("""
                    SELECT id, name, CASE WHEN revoked=1 THEN 'revoked'
                                         WHEN token_hash IS NULL THEN 'pending'
                                         ELSE 'active' END, expires
                    FROM phones
                    WHERE revoked=1 OR token_hash IS NOT NULL OR expires>?
                    ORDER BY name, id
                """, (now(),)):
                    line = dict(id=phone_id, name=name, status=status)
                    if status == "pending":
                        line["expires"] = expires
                    print(json.dumps(line))
            else:
                changed = db.execute("""
                    UPDATE phones SET revoked=1, invite_hash=NULL, token_hash=NULL WHERE id=?
                """, (args.id,)).rowcount
                if not changed:
                    parser.error("Guest phone or invitation not found")
        if args.command == "create":
            print("-".join(code[i:i + 4] for i in range(0, len(code), 4)))
    except sqlite3.Error as error:
        parser.exit(1, "Cannot update guest access (start the server with this data directory "
                       "first): {}\n".format(error))


if __name__ == "__main__":
    main()
