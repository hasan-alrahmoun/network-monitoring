"""Disposable T06 experiments only: no production models or persistence ports."""

import json
import math
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier


@contextmanager
def connection(path, busy_ms=5000):
    db = sqlite3.connect(path, isolation_level=None, timeout=busy_ms / 1000)
    try:
        db.execute(f"PRAGMA busy_timeout={int(busy_ms)}")
        db.execute("PRAGMA synchronous=FULL")
        yield db
    finally:
        db.close()


def initialize(path, mode):
    if mode not in ("WAL", "DELETE"):
        raise ValueError("Unsupported experimental journal mode")
    with connection(path) as db:
        actual = db.execute(f"PRAGMA journal_mode={mode}").fetchone()[0]
        if actual.upper() != mode:
            raise RuntimeError("Requested journal mode unavailable")
        db.executescript("""
            CREATE TABLE experiment_ledger (id TEXT PRIMARY KEY, kind TEXT NOT NULL);
            CREATE TABLE experiment_samples (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE experiment_state (device INTEGER PRIMARY KEY, revision INTEGER NOT NULL);
            CREATE TABLE experiment_alert (device INTEGER PRIMARY KEY, revision INTEGER NOT NULL);
        """)
        for device in range(20):  # Synthetic reference fixture, not a device limit.
            db.execute("INSERT INTO experiment_state VALUES (?,0)", (device,))
            db.execute("INSERT INTO experiment_alert VALUES (?,0)", (device,))


def classify(error):
    code = getattr(error, "sqlite_errorcode", -1) & 255
    if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return "LOCK_CONTENTION"
    if isinstance(error, sqlite3.IntegrityError):
        return "INTEGRITY_ERROR"
    return "EXECUTION_ERROR"


def write_transaction(db, kind, sequence, *, hold=0, fail=False):
    key = f"{kind}:{sequence}"
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO experiment_ledger VALUES (?,?)", (key, kind))
        if kind == "state":
            device = sequence % 20
            db.execute("UPDATE experiment_state SET revision=revision+1 WHERE device=?", (device,))
            if fail:
                raise RuntimeError("Injected transaction failure")
            db.execute("UPDATE experiment_alert SET revision=revision+1 WHERE device=?", (device,))
        else:
            db.execute("INSERT INTO experiment_samples VALUES (?,?)", (key, "x" * 128))
            if fail:
                raise RuntimeError("Injected transaction failure")
        if hold:
            time.sleep(hold)
        db.execute("COMMIT")
        return key
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def dashboard_read(db, hold=0):
    try:
        db.execute("BEGIN")
        count = db.execute("SELECT count(*) FROM experiment_ledger").fetchone()[0]
        mismatches = db.execute("""SELECT count(*) FROM experiment_state s
            JOIN experiment_alert a USING(device) WHERE s.revision != a.revision""").fetchone()[0]
        if hold:
            time.sleep(hold)
        db.execute("COMMIT")
        if mismatches:
            raise AssertionError("Partial state/alert update observed")
        return count
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def distribution(values):
    ordered = sorted(values)
    if not ordered:
        return {"n": 0, "min_ms": None, "p50_ms": None, "p95_ms": None, "max_ms": None}
    return {"n": len(values), "min_ms": round(ordered[0], 3),
            "p50_ms": round(ordered[math.ceil(len(values)*0.5)-1], 3),
            "p95_ms": round(ordered[math.ceil(len(values)*0.95)-1], 3),
            "max_ms": round(ordered[-1], 3)}


def experiment(path, mode, busy_ms):
    initialize(path, mode)
    barrier = Barrier(6, timeout=10)
    started = time.perf_counter()
    def worker(kind):
        records = []
        with connection(path, busy_ms) as db:
            barrier.wait()
            for sequence in range(80 if kind.startswith("read") else 40):
                before = time.perf_counter()
                key, outcome = None, "SUCCESS"
                try:
                    if kind.startswith("read"):
                        dashboard_read(db, hold=0.002)
                    else:
                        key = write_transaction(db, kind, sequence, hold=0.002)
                except Exception as error:
                    outcome = classify(error)
                records.append((key, outcome, (time.perf_counter()-before)*1000))
                time.sleep(0.001)  # Assumed think time; no target production rate.
        return kind, records
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(worker, ("icmp", "snmp", "syslog", "state", "read1", "read2")))
    elapsed = time.perf_counter()-started
    by_kind = {}
    expected = set()
    for kind, records in results:
        good = [item for item in records if item[1] == "SUCCESS"]
        for key, _, _ in good:
            if key is not None:
                expected.add(key)
        by_kind[kind] = {
            "attempted": len(records), "successful": len(good), "failed": len(records)-len(good),
            "lock_failures": sum(item[1] == "LOCK_CONTENTION" for item in records),
            "permanent_failures": sum(item[1] not in ("SUCCESS", "LOCK_CONTENTION") for item in records),
            "latency_all": distribution([item[2] for item in records]),
            "latency_success": distribution([item[2] for item in good]),
        }
    with connection(path) as db:
        actual = {row[0] for row in db.execute("SELECT id FROM experiment_ledger")}
        samples = {row[0] for row in db.execute("SELECT id FROM experiment_samples")}
        mismatch = db.execute("""SELECT count(*) FROM experiment_state s JOIN experiment_alert a
            USING(device) WHERE s.revision != a.revision""").fetchone()[0]
        revisions = db.execute("SELECT sum(revision) FROM experiment_state").fetchone()[0]
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        before_state = db.execute("SELECT * FROM experiment_state ORDER BY device").fetchall()
        before_alert = db.execute("SELECT * FROM experiment_alert ORDER BY device").fetchall()
        try:
            write_transaction(db, "state", 9999, fail=True)
        except RuntimeError:
            pass
        rollback_ok = (
            db.execute("SELECT * FROM experiment_state ORDER BY device").fetchall() == before_state
            and db.execute("SELECT * FROM experiment_alert ORDER BY device").fetchall() == before_alert
            and not db.execute("SELECT 1 FROM experiment_ledger WHERE id='state:9999'").fetchall()
        )
        recovery_key = write_transaction(db, "recovery", 0)
        recovery_ok = db.execute("SELECT count(*) FROM experiment_samples WHERE id=?", (recovery_key,)).fetchone()[0] == 1
    state_success = by_kind["state"]["successful"]
    valid = (actual == expected and samples == {key for key in expected if not key.startswith("state:")}
             and not mismatch and revisions == state_success and integrity == "ok" and recovery_ok and rollback_ok)
    if not valid:
        raise AssertionError("Experiment data integrity failed")
    writes = sum(by_kind[k]["successful"] for k in ("icmp", "snmp", "syslog", "state"))
    reads = sum(by_kind[k]["successful"] for k in ("read1", "read2"))
    def summary(is_read):
        records = [item for kind, items in results if kind.startswith("read") == is_read for item in items]
        return {"attempted": len(records), "successful": sum(item[1] == "SUCCESS" for item in records),
                "failed": sum(item[1] != "SUCCESS" for item in records),
                "lock_failures": sum(item[1] == "LOCK_CONTENTION" for item in records),
                "latency_all": distribution([item[2] for item in records]),
                "latency_success": distribution([item[2] for item in records if item[1] == "SUCCESS"])}
    return {"journal": mode, "busy_ms": busy_ms, "elapsed_s": round(elapsed, 4),
            "writes": summary(False), "reads": summary(True),
            "write_commits_per_s": round(writes/elapsed, 2), "successful_ops_per_s": round((writes+reads)/elapsed, 2),
            "workloads": by_kind, "integrity": {"expected_commits": len(expected), "actual_commits": len(actual),
            "missing": len(expected-actual), "unexpected": len(actual-expected), "duplicate_ids": len(actual) != len(expected),
            "partial_updates": mismatch, "state_revisions": revisions, "state_commits": state_success,
            "integrity_check": integrity, "recovery_write": recovery_ok, "injected_rollback": rollback_ok}}


def sqlalchemy_check(path):
    from sqlalchemy import create_engine, event
    from sqlalchemy.pool import NullPool
    engine = create_engine("sqlite:///" + str(path), poolclass=NullPool,
                           connect_args={"isolation_level": None, "timeout": 5})
    @event.listens_for(engine, "begin")
    def begin(conn):
        conn.exec_driver_sql("BEGIN")
    try:
        with engine.begin() as db:
            db.exec_driver_sql("CREATE TABLE experiment_core (id INTEGER PRIMARY KEY, value INTEGER)")
            db.exec_driver_sql("INSERT INTO experiment_core VALUES (1,0)")
        try:
            with engine.begin() as db:
                db.exec_driver_sql("UPDATE experiment_core SET value=1")
                raise RuntimeError("Injected SQLAlchemy rollback")
        except RuntimeError:
            pass
        with engine.connect() as db:
            assert db.exec_driver_sql("SELECT value FROM experiment_core").scalar_one() == 0
        return "commit/rollback verified, explicit BEGIN, NullPool, engine disposed"
    finally:
        engine.dispose()


def main(directory):
    import platform
    import sqlalchemy
    from pathlib import Path
    root = Path(directory)
    result = {"python": sys.version, "os": platform.platform(), "sqlite": sqlite3.sqlite_version,
              "sqlalchemy": sqlalchemy.__version__, "experimental_assumptions": {
                  "writers": 4, "readers": 2, "writes_per_writer": 40, "reads_per_reader": 80,
                  "write_hold_ms": 2, "read_hold_ms": 2, "think_ms": 1, "synthetic_devices": 20,
                  "busy_candidates_ms": [0, 50, 5000], "synchronous": "FULL"}, "runs": []}
    for mode in ("WAL", "DELETE"):
        for busy in (0, 50, 5000):
            result["runs"].append(experiment(root / f"{mode}-{busy}.sqlite", mode, busy))
    result["sqlalchemy_check"] = sqlalchemy_check(root / "core.sqlite")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main(sys.argv[1])
