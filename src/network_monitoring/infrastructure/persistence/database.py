"""Explicit, file-backed SQLite connections. No startup migrations or retries."""

from pathlib import Path
import sqlite3

from sqlalchemy import URL, create_engine, event
from sqlalchemy.pool import NullPool


def create_sqlite_engine(path: str | Path, *, require_existing: bool = False):
    path = Path(path).resolve()

    def connect():
        # Refuse an existing WAL-format file before SQLite can open it. This is
        # a local safeguard, not protection against another process changing it.
        if path.exists():
            with path.open("rb") as database:
                header = database.read(20)
            if len(header) >= 20 and (header[18] == 2 or header[19] == 2):
                raise RuntimeError("Refusing to open a WAL-format SQLite database")
        # Offline maintenance must never create a missing target, including if
        # it disappears between validation and a later NullPool connection.
        target = path.as_uri() + "?mode=rw" if require_existing else path
        return sqlite3.connect(target, uri=require_existing, isolation_level=None, timeout=5.0,
                               autocommit=sqlite3.LEGACY_TRANSACTION_CONTROL)

    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(path)),
        poolclass=NullPool,
        creator=connect,
        hide_parameters=require_existing,
    )

    @event.listens_for(engine, "connect")
    def configure(connection, _record):
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA busy_timeout=5000")
            # Never request WAL, including on the affected SQLite 3.50.4 runtime.
            if cursor.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise RuntimeError("DELETE journal mode unavailable")
            cursor.execute("PRAGMA synchronous=FULL")
            cursor.execute("PRAGMA foreign_keys=ON")
            for pragma, expected in (("synchronous", 2), ("foreign_keys", 1),
                                     ("busy_timeout", 5000)):
                if cursor.execute(f"PRAGMA {pragma}").fetchone()[0] != expected:
                    raise RuntimeError(f"SQLite {pragma} configuration failed")
        finally:
            cursor.close()

    @event.listens_for(engine, "begin")
    def begin(connection):
        # Real BEGIN includes DDL and SELECT, avoiding sqlite legacy transaction mode.
        connection.exec_driver_sql(
            "BEGIN IMMEDIATE" if connection.get_execution_options().get("sqlite_begin_immediate", False)
            else "BEGIN")

    return engine
