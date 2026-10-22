import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from network_monitoring.infrastructure.sqlite_feasibility import (
    classify, connection, dashboard_read, initialize, sqlalchemy_check, write_transaction,
)


@pytest.fixture(params=["WAL", "DELETE"])
def database(tmp_path, request):
    path = tmp_path / "experiment.sqlite"
    initialize(path, request.param)
    return path


def test_commit_rollback_and_atomic_state_alert(database):
    with connection(database) as db:
        write_transaction(db, "state", 0)
        for kind in ("state", "icmp"):
            with pytest.raises(RuntimeError, match="Injected"):
                write_transaction(db, kind, 1, fail=True)
        assert db.execute("SELECT id FROM experiment_ledger").fetchall() == [("state:0",)]
        assert db.execute("SELECT count(*) FROM experiment_samples").fetchone()[0] == 0
        assert db.execute("SELECT revision FROM experiment_state WHERE device=1").fetchone()[0] == 0
        assert db.execute("SELECT revision FROM experiment_alert WHERE device=1").fetchone()[0] == 0
        assert dashboard_read(db) == 1
        assert not db.in_transaction


def test_duplicate_transaction_rolls_back_without_losing_commit(database):
    with connection(database) as db:
        write_transaction(db, "syslog", 0)
        with pytest.raises(sqlite3.IntegrityError) as error:
            write_transaction(db, "syslog", 0)
        assert classify(error.value) == "INTEGRITY_ERROR"
        assert dashboard_read(db) == 1
        assert db.execute("SELECT count(*) FROM experiment_samples").fetchone()[0] == 1


@pytest.mark.parametrize("busy_ms", [0, 20])
def test_busy_timeout_lock_failure_and_recovery(database, busy_ms):
    with connection(database) as holder, connection(database, busy_ms) as contender:
        assert contender.execute("PRAGMA busy_timeout").fetchone()[0] == busy_ms
        holder.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError) as error:
            write_transaction(contender, "snmp", 0)
        assert classify(error.value) == "LOCK_CONTENTION"
        assert not contender.in_transaction
        holder.execute("ROLLBACK")
        # New operation after lock release, not an automatic hidden retry.
        write_transaction(contender, "snmp", 1)
        assert contender.execute("SELECT id FROM experiment_ledger").fetchall() == [("snmp:1",)]


def test_independent_reader_sees_only_atomic_state(database):
    ready, release = Event(), Event()
    def writer():
        with connection(database) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE experiment_state SET revision=1 WHERE device=0")
            ready.set()
            try:
                if not release.wait(5):
                    raise RuntimeError("Test synchronization timeout")
                db.execute("UPDATE experiment_alert SET revision=1 WHERE device=0")
                db.execute("COMMIT")
            finally:
                if db.in_transaction:
                    db.execute("ROLLBACK")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(writer)
        try:
            assert ready.wait(5)
            with connection(database, 0) as reader:
                assert dashboard_read(reader) == 0
                assert reader.execute("SELECT revision FROM experiment_state WHERE device=0").fetchone()[0] == 0
        finally:
            release.set()
        future.result(timeout=5)
    with connection(database) as reader:
        assert reader.execute("SELECT revision FROM experiment_state WHERE device=0").fetchone()[0] == 1
        assert reader.execute("SELECT revision FROM experiment_alert WHERE device=0").fetchone()[0] == 1


def test_long_reader_snapshot_wal_vs_delete(database):
    with connection(database, 0) as reader, connection(database, 0) as writer:
        mode = reader.execute("PRAGMA journal_mode").fetchone()[0]
        reader.execute("BEGIN")
        assert reader.execute("SELECT count(*) FROM experiment_ledger").fetchone()[0] == 0
        if mode == "wal":
            write_transaction(writer, "icmp", 0)
            assert reader.execute("SELECT count(*) FROM experiment_ledger").fetchone()[0] == 0
        else:
            with pytest.raises(sqlite3.OperationalError) as error:
                write_transaction(writer, "icmp", 0)
            assert classify(error.value) == "LOCK_CONTENTION"
        reader.execute("COMMIT")
        assert dashboard_read(reader) == (1 if mode == "wal" else 0)
        write_transaction(writer, "recovery", 0)
        assert reader.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_connection_closes_on_exception(database):
    with pytest.raises(RuntimeError):
        with connection(database) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO experiment_ledger VALUES ('abandoned','test')")
            raise RuntimeError("failure")
    with pytest.raises(sqlite3.ProgrammingError):
        db.execute("SELECT 1")
    with connection(database) as reopened:
        assert dashboard_read(reopened) == 0
        write_transaction(reopened, "recovered", 0)


def test_nonlock_operational_failure_is_not_transient(database):
    with connection(database) as db:
        with pytest.raises(sqlite3.OperationalError) as error:
            db.execute("SELECT * FROM nonexistent_table")
        assert classify(error.value) == "EXECUTION_ERROR"


def test_sqlalchemy_explicit_transaction_compatibility(tmp_path):
    assert "commit/rollback verified" in sqlalchemy_check(tmp_path / "core.sqlite")
