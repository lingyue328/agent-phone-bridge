"""A small local queue. Only the operator command claims requests for dialing."""

import os
import re
import sqlite3
import stat
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


class RequestError(ValueError):
    pass


def identifier(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (AttributeError, ValueError, TypeError) as exc:
        raise RequestError("Expected a UUID request ID.") from exc


class Queue:
    def __init__(self, directory: Path):
        self.directory = directory

    def _file(self) -> Path:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.directory.lstat()
        if self.directory.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RequestError("Use a private state directory owned by the current user (0700).")
        path = self.directory / "calls.sqlite3"
        fd = os.open(path, os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDWR, 0o600)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode):
                raise RequestError("Use a private state database owned by the current user (0600).")
        finally:
            os.close(fd)
        return path

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(self._file(), timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("BEGIN IMMEDIATE")
                db.execute("""
                    CREATE TABLE IF NOT EXISTS calls(
                        id TEXT PRIMARY KEY, destination TEXT, purpose TEXT,
                        state TEXT NOT NULL, expires INTEGER NOT NULL, elapsed_ms INTEGER,
                        answer_ms INTEGER, result TEXT
                    )
                """)
                db.execute(
                    """
                    UPDATE calls SET state='expired',destination=NULL,purpose=NULL
                    WHERE state='pending' AND expires <= ?
                """,
                    (int(time.time()),),
                )
                yield db
        finally:
            db.close()

    @staticmethod
    def _row(db, request_id):
        row = db.execute("SELECT * FROM calls WHERE id=?", (identifier(request_id),)).fetchone()
        if row is None:
            raise RequestError("Call request not found.")
        return row

    @staticmethod
    def _receipt(row):
        return {
            key: row[key]
            for key in ("id", "state", "expires", "elapsed_ms", "answer_ms", "result")
            if row[key] is not None
        }

    def prepare(self, request_id: str, destination: str, purpose: str) -> dict:
        request_id = identifier(request_id)
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", destination):
            raise RequestError("Use an international E.164 phone number.")
        purpose = purpose.strip()
        if not 1 <= len(purpose) <= 400 or not purpose.isprintable():
            raise RequestError("Use a short, printable call purpose.")
        with self._connection() as db:
            db.execute(
                """
                INSERT OR IGNORE INTO calls(id,destination,purpose,state,expires)
                VALUES(?,?,?,'pending',?)
            """,
                (request_id, destination, purpose, int(time.time()) + 600),
            )
            row = self._row(db, request_id)
            if row["state"] == "pending" and (row["destination"], row["purpose"]) != (destination, purpose):
                raise RequestError("This request ID is already bound to another call.")
            return self._receipt(row)

    def status(self, request_id: str) -> dict:
        with self._connection() as db:
            return self._receipt(self._row(db, request_id))

    def review(self, request_id: str) -> tuple[str, str]:
        with self._connection() as db:
            row = self._row(db, request_id)
            if row["state"] != "pending":
                raise RequestError("Only a pending request can be approved.")
            return row["destination"], row["purpose"]

    def claim(self, request_id: str) -> tuple[str, str]:
        with self._connection() as db:
            row = self._row(db, request_id)
            if row["state"] != "pending":
                raise RequestError("This request is no longer available to dial.")
            if db.execute("SELECT 1 FROM calls WHERE state='running' LIMIT 1").fetchone():
                raise RequestError("Another call is running or awaits operator review.")
            db.execute(
                "UPDATE calls SET state='running',destination=NULL,purpose=NULL WHERE id=?", (row["id"],)
            )
            return row["destination"], row["purpose"]

    def finish(self, request_id: str, result: str, elapsed_ms: int, answer_ms: int | None):
        with self._connection() as db:
            row = self._row(db, request_id)
            if row["state"] != "running":
                raise RequestError("Only a running call has a result.")
            db.execute(
                """
                UPDATE calls SET state='finished',result=?,elapsed_ms=?,answer_ms=? WHERE id=?
            """,
                (result, elapsed_ms, answer_ms, row["id"]),
            )

    def cancel(self, request_id: str) -> dict:
        with self._connection() as db:
            row = self._row(db, request_id)
            if row["state"] == "pending":
                db.execute(
                    "UPDATE calls SET state='cancelled',destination=NULL,purpose=NULL WHERE id=?",
                    (row["id"],),
                )
            return self._receipt(self._row(db, request_id))

    def resolve(self, request_id: str) -> dict:
        with self._connection() as db:
            row = self._row(db, request_id)
            if row["state"] != "running":
                raise RequestError("Only a stranded running request can be resolved.")
            db.execute("UPDATE calls SET state='finished',result='unknown' WHERE id=?", (row["id"],))
            return self._receipt(self._row(db, request_id))


def local_queue() -> Queue:
    state_home = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    return Queue(Path(os.environ.get("PHONE_BRIDGE_STATE", state_home / "agent-phone-bridge")))
