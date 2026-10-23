"""Explicit, file-backed SQLite connections. No startup migrations or retries."""

from pathlib import Path
import sqlite3

from sqlalchemy import URL, create_engine, event
from sqlalchemy.pool import NullPool

from .writer_admission import WriterAdmission


class _WriterConnection(sqlite3.Connection):
    """A writer turn follows actual native transaction/connection lifetime."""
    _writer_admission = None
    _writer_ticket = None

    def _admit_writer(self):
        if self._writer_ticket is None:
            self._writer_ticket = self._writer_admission.acquire()

    def _release_writer(self):
        if self._writer_ticket is not None:
            ticket, self._writer_ticket = self._writer_ticket, None
            self._writer_admission.release(ticket)

    def commit(self):
        # On failure retain the turn until rollback/close actually completes.
        super().commit()
        self._release_writer()

    def rollback(self):
        try:
            super().rollback()
        except BaseException:
            # Do not admit another writer while failed cleanup may hold a lock.
            self.close()
            raise
        self._release_writer()

    def close(self):
        # sqlite close rolls back pending work. Release only after native close.
        super().close()
        self._release_writer()


def create_sqlite_engine(path: str | Path, *, require_existing: bool = False):
    path = Path(path).resolve()
    writer_admission = WriterAdmission()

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
        connection = sqlite3.connect(target, uri=require_existing, isolation_level=None, timeout=5.0,
                                     autocommit=sqlite3.LEGACY_TRANSACTION_CONTROL,
                                     factory=_WriterConnection)
        connection._writer_admission = writer_admission
        return connection

    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(path)),
        poolclass=NullPool,
        creator=connect,
        hide_parameters=require_existing,
    )
    engine._writer_admission = writer_admission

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
        if not connection.get_execution_options().get("sqlite_begin_immediate", False):
            connection.exec_driver_sql("BEGIN")
            return
        native = connection.connection.dbapi_connection
        native._admit_writer()
        try:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        except BaseException:
            # A failed BEGIN owns no SQLite transaction. If an after-execute
            # hook failed after BEGIN succeeded, rollback/close retains the turn.
            if native._writer_ticket is not None and not native.in_transaction:
                native._release_writer()
            raise

    return engine
