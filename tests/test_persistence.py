"""T07 migrations and constraints: disposable DELETE-only file databases."""

from pathlib import Path
import sqlite3

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence import models as m

ROOT = Path(__file__).resolve().parents[1]


def config(path):
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["database_path"] = path
    return cfg


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "t07.sqlite"
    cfg = config(path)
    command.upgrade(cfg, "head")
    engine = create_sqlite_engine(path)
    try:
        yield engine, cfg
    finally:
        engine.dispose()


def seed(connection):
    connection.execute(m.devices.insert(), [dict(id=1, name="old", ipv4_address=1),
                                           dict(id=2, name="other", ipv4_address=2)])
    connection.execute(m.roles.insert().values(id=1, name="Administrator"))
    connection.execute(m.users.insert().values(id=1, username="admin", password_hash="hash", role_id=1))
    connection.execute(m.transitions.insert(), [
        dict(id=1, device_id=1, occurred_at=10, previous_status="UP", new_status="DOWN"),
        dict(id=2, device_id=1, occurred_at=20, previous_status="DOWN", new_status="UP"),
        dict(id=3, device_id=1, occurred_at=30, previous_status="UP", new_status="DOWN"),
    ])
    connection.execute(m.interfaces.insert().values(id=1, device_id=1, if_index=1))
    connection.execute(m.snmp_collections.insert().values(id=1, device_id=1, collected_at=10, outcome="SUCCESS"))


def test_migration_repeat_parity_downgrade_reupgrade(database):
    engine, cfg = database
    with engine.begin() as c:
        seed(c)
    command.upgrade(cfg, "head")
    with engine.connect() as c:
        assert c.scalar(select(m.devices.c.name).where(m.devices.c.id == 1)) == "old"
        assert set(inspect(c).get_table_names()) == set(m.metadata.tables) | {"alembic_version"}
        assert compare_metadata(MigrationContext.configure(c), m.metadata) == []
        assert c.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert c.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"
    command.downgrade(cfg, "base")
    with engine.connect() as c:
        assert inspect(c).get_table_names() == ["alembic_version"]
        assert c.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='trigger'").all() == []
    command.upgrade(cfg, "head")
    with engine.connect() as c:
        assert c.scalar(select(m.devices.c.id)) is None
        assert compare_metadata(MigrationContext.configure(c), m.metadata) == []
        assert set(c.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='trigger'").scalars()) == {"alerts_resolved_terminal", "auth_sessions_update_guard"} | set(m.ICMP_TRIGGERS) | set(m.SNMP_TRIGGERS)
        assert c.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert c.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"


def test_pragmas_on_simultaneous_and_reopened_connections(database):
    engine, _ = database
    with engine.connect() as first, engine.connect() as second:
        for c in (first, second):
            assert [c.exec_driver_sql(f"PRAGMA {p}").scalar() for p in
                    ("journal_mode", "synchronous", "busy_timeout", "foreign_keys")] == ["delete", 2, 5000, 1]
    engine.dispose()
    with engine.connect() as c:
        assert c.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_wal_header_refused_before_sqlite_open(tmp_path, monkeypatch):
    path = tmp_path / "fake-wal.sqlite"
    path.write_bytes(b"SQLite format 3\0" + bytes([16, 0, 2, 2]))
    def forbidden(*args, **kwargs):
        pytest.fail("SQLite must not open a WAL-format file")
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    engine = create_sqlite_engine(path)
    try:
        with pytest.raises(RuntimeError, match="WAL-format"):
            engine.connect()
    finally:
        engine.dispose()


def test_ipv4_soft_delete_history_and_interface_reuse(database):
    engine, _ = database
    with engine.begin() as c:
        seed(c)
        c.execute(m.icmp_checks.insert().values(device_id=1, checked_at=10, outcome="SUCCESS", rtt_ms=1))
        c.execute(m.metrics.insert().values(device_id=1, collection_id=1, interface_id=1,
                                          collected_at=10, in_octets="18446744073709551615"))
    for statement in (m.devices.insert().values(name="duplicate", ipv4_address=1),
                      m.interfaces.insert().values(device_id=1, if_index=1),
                      m.devices.delete().where(m.devices.c.id == 1)):
        with pytest.raises(IntegrityError), engine.begin() as c:
            c.execute(statement)
    with engine.begin() as c:
        c.execute(m.devices.update().where(m.devices.c.id == 1).values(deleted_at=100))
        c.execute(m.devices.insert().values(id=3, name="replacement", ipv4_address=1))
        c.execute(m.interfaces.update().where(m.interfaces.c.id == 1).values(retired_at=100))
        c.execute(m.interfaces.insert().values(id=2, device_id=1, if_index=1))
        assert c.scalar(select(m.icmp_checks.c.device_id)) == 1
        assert c.scalar(select(m.metrics.c.interface_id)) == 1
        assert c.scalar(select(m.metrics.c.in_octets)) == "18446744073709551615"
    for statement in (m.devices.update().where(m.devices.c.id == 1).values(deleted_at=None),
                      m.interfaces.update().where(m.interfaces.c.id == 1).values(retired_at=None)):
        with pytest.raises(IntegrityError), engine.begin() as c:
            c.execute(statement)


@pytest.mark.parametrize("statement", [
    m.devices.insert().values(name="bad", ipv4_address=-1),
    m.devices.insert().values(name="bad", ipv4_address=4294967296),
    m.devices.insert().values(name="bad", ipv4_address=4, availability_status="BAD"),
    m.icmp_checks.insert().values(device_id=99, checked_at=1, outcome="NO_RESPONSE"),
    m.icmp_checks.insert().values(device_id=1, checked_at=1, outcome="NO_RESPONSE", rtt_ms=1),
    m.icmp_checks.insert().values(device_id=1, checked_at=1, outcome="SUCCESS", rtt_ms=-1),
    m.icmp_checks.insert().values(device_id=1, checked_at=1, outcome="SUCCESS"),
    m.configurations.insert().values(device_id=1, icmp_interval_seconds=0, snmp_interval_seconds=60),
    m.interfaces.insert().values(device_id=1, if_index=0),
    m.metrics.insert().values(device_id=2, collection_id=1, interface_id=1, collected_at=1),
    m.metrics.insert().values(device_id=1, collection_id=1, interface_id=1, collected_at=1, in_octets="18446744073709551616"),
    m.metrics.insert().values(device_id=1, collection_id=1, interface_id=1, collected_at=1, out_octets="01"),
    m.syslog_messages.insert().values(received_at=1, source_address="unknown", raw_message="raw", severity=8),
    m.alerts.insert().values(device_id=2, transition_id=1, created_at=10),
    m.alerts.insert().values(device_id=1, transition_id=2, created_at=20),
    m.alerts.insert().values(device_id=1, transition_id=1, created_at=10, status="ACKNOWLEDGED"),
    m.alerts.insert().values(device_id=1, transition_id=1, created_at=10, status="RESOLVED", resolved_at=9),
])
def test_invalid_rows_rejected(database, statement):
    engine, _ = database
    with engine.begin() as c:
        seed(c)
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(statement)


@pytest.mark.parametrize("sql", [
    "INSERT INTO icmp_checks(device_id,checked_at,outcome,rtt_ms) VALUES (1,1,'SUCCESS','bad')",
    "INSERT INTO monitoring_configurations(device_id,icmp_interval_seconds,snmp_interval_seconds) VALUES (1,0.5,60)",
    "INSERT INTO network_interfaces(device_id,if_index) VALUES (1,1.5)",
    "INSERT INTO snmp_collections(device_id,collected_at,outcome,uptime_ticks) VALUES (1,1,'SUCCESS',0.5)",
])
def test_raw_numeric_constraints(database, sql):
    engine, _ = database
    with engine.begin() as c:
        seed(c)
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.exec_driver_sql(sql)


def test_alert_uniqueness_ack_resolution_and_unknown_syslog(database):
    engine, _ = database
    with engine.begin() as c:
        seed(c)
        c.execute(m.alerts.insert().values(id=1, device_id=1, transition_id=1, created_at=10))
        c.execute(m.syslog_messages.insert().values(received_at=1, source_address="192.0.2.99", raw_message="unparsed"))
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(m.alerts.insert().values(device_id=1, transition_id=3, created_at=30))
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.exec_driver_sql("UPDATE devices SET monitoring_enabled=2 WHERE id=1")
    with engine.begin() as c:
        c.execute(m.alerts.update().where(m.alerts.c.id == 1).values(
            status="ACKNOWLEDGED", acknowledged_at=11, acknowledged_by_id=1))
        assert c.scalar(select(m.devices.c.availability_status).where(m.devices.c.id == 1)) == "UNKNOWN"
        c.execute(m.alerts.update().where(m.alerts.c.id == 1).values(status="RESOLVED", resolved_at=20))
        c.execute(m.alerts.insert().values(device_id=1, transition_id=3, created_at=30))
        assert c.scalar(select(m.syslog_messages.c.device_id)) is None
    with pytest.raises(IntegrityError, match="Cannot modify resolved alert lifecycle"), engine.begin() as c:
        c.execute(m.alerts.update().where(m.alerts.c.id == 1).values(acknowledged_at=12))


def test_constraints_configuration_user_and_metrics_uniqueness(database):
    engine, _ = database
    with engine.begin() as c:
        seed(c)
        c.execute(m.configurations.insert().values(device_id=1, icmp_interval_seconds=30, snmp_interval_seconds=60))
        c.execute(m.metrics.insert().values(device_id=1, collection_id=1, interface_id=1, collected_at=10))
    for statement in (
        m.roles.insert().values(name="invented"),
        m.users.insert().values(username="admin", password_hash="hash", role_id=1),
        m.configurations.insert().values(device_id=1, icmp_interval_seconds=30, snmp_interval_seconds=60),
        m.metrics.insert().values(device_id=1, collection_id=1, interface_id=1, collected_at=11),
        m.interfaces.delete().where(m.interfaces.c.id == 1),
        m.snmp_collections.delete().where(m.snmp_collections.c.id == 1),
    ):
        with pytest.raises(IntegrityError), engine.begin() as c:
            c.execute(statement)


def test_failed_transaction_leaves_no_partial_history(database):
    engine, _ = database
    with engine.begin() as c:
        seed(c)
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(m.devices.update().where(m.devices.c.id == 1).values(availability_status="DOWN"))
        c.execute(m.icmp_checks.insert().values(device_id=1, checked_at=10, outcome="NO_RESPONSE"))
        c.execute(m.alerts.insert().values(device_id=1, transition_id=999, created_at=10))
    with engine.connect() as c:
        assert c.scalar(select(m.devices.c.availability_status).where(m.devices.c.id == 1)) == "UNKNOWN"
        assert c.scalar(select(m.icmp_checks.c.id)) is None


def test_lock_error_surfaces_without_retry_and_recovers(database):
    from sqlalchemy.exc import OperationalError
    engine, _ = database
    with engine.begin() as c:
        seed(c)
    with engine.connect() as holder, engine.connect() as contender:
        contender.exec_driver_sql("PRAGMA busy_timeout=0")  # test-only immediate failure
        holder.execute(m.devices.update().where(m.devices.c.id == 1).values(name="held"))
        with pytest.raises(OperationalError, match="locked"):
            contender.execute(m.devices.update().where(m.devices.c.id == 1).values(name="contender"))
        contender.rollback()
        holder.rollback()
    with engine.begin() as c:
        assert c.scalar(select(m.devices.c.name).where(m.devices.c.id == 1)) == "old"
        c.execute(m.devices.update().where(m.devices.c.id == 1).values(name="recovered"))


def test_atomic_rollback_ddl_and_orm_relationship(database):
    engine, _ = database
    with engine.begin() as c:
        seed(c)
    with pytest.raises(RuntimeError, match="injected"), Session(engine) as session:
        with session.begin():
            device = session.get(m.Device, 1)
            device.availability_status = "DOWN"
            session.add(m.Alert(device_id=1, transition_id=1, created_at=10))
            session.flush()
            raise RuntimeError("injected")
    with Session(engine) as session:
        assert session.get(m.Device, 1).availability_status == "UNKNOWN"
        assert session.scalar(select(m.Alert)) is None
        with session.begin_nested():
            device = session.get(m.Device, 1)
            device.configuration = m.MonitoringConfiguration(icmp_interval_seconds=30, snmp_interval_seconds=60)
        session.commit()
    with Session(engine) as session:
        assert session.get(m.Device, 1).configuration.snmp_interval_seconds == 60
    with pytest.raises(RuntimeError), engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE rollback_probe (id INTEGER)")
        raise RuntimeError("injected")
    with engine.connect() as c:
        assert "rollback_probe" not in inspect(c).get_table_names()


@pytest.fixture(params=["migration", "metadata"])
def integrity_database(tmp_path, request):
    path = tmp_path / f"{request.param}.sqlite"
    if request.param == "migration":
        command.upgrade(config(path), "head")
    engine = create_sqlite_engine(path)
    try:
        if request.param == "metadata":
            m.metadata.create_all(engine)
        with engine.begin() as c:
            seed(c)
        yield engine
    finally:
        engine.dispose()


TIMESTAMPS = [
    ("devices", "deleted_at", True), ("network_interfaces", "retired_at", True),
    ("icmp_checks", "checked_at", False), ("snmp_collections", "collected_at", False),
    ("interface_metrics", "collected_at", False), ("syslog_messages", "received_at", False),
    ("status_transitions", "occurred_at", False), ("alerts", "created_at", False),
    ("alerts", "acknowledged_at", True), ("alerts", "resolved_at", True),
]


def timestamp_row(table, column, value):
    rows = {
        "devices": dict(name="new", ipv4_address=3),
        "network_interfaces": dict(device_id=1, if_index=2),
        "icmp_checks": dict(device_id=1, outcome="NO_RESPONSE"),
        "snmp_collections": dict(device_id=1, outcome="REQUEST_TIMEOUT"),
        "interface_metrics": dict(device_id=1, collection_id=1, interface_id=1),
        "syslog_messages": dict(source_address="192.0.2.1", raw_message="raw"),
        "status_transitions": dict(device_id=1, previous_status="UP", new_status="DOWN"),
        "alerts": dict(device_id=1, transition_id=1, created_at=-100),
    }
    row = rows[table]
    row[column] = value
    if column == "acknowledged_at" and value is not None:
        row.update(status="ACKNOWLEDGED", acknowledged_by_id=1)
    if column == "resolved_at" and value is not None:
        row.update(status="RESOLVED")
    return row


def raw_insert(c, table, values):
    columns = ",".join(values)
    placeholders = ",".join("?" for _ in values)
    return c.exec_driver_sql(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(values.values()))


@pytest.mark.parametrize("table,column,nullable", TIMESTAMPS)
@pytest.mark.parametrize("value", ["invalid", 10.5, b"123", None, 123])
def test_timestamp_storage_on_both_schema_paths(integrity_database, table, column, nullable, value):
    engine = integrity_database
    row = timestamp_row(table, column, value)
    if type(value) is int or (nullable and value is None):
        with engine.begin() as c:
            inserted = raw_insert(c, table, row).lastrowid
            storage = c.exec_driver_sql(f"SELECT typeof({column}) FROM {table} WHERE id=?", (inserted,)).scalar()
            assert storage == ("null" if value is None else "integer")
    else:
        with pytest.raises(IntegrityError), engine.begin() as c:
            raw_insert(c, table, row)


@pytest.mark.parametrize("column", ["in_octets", "out_octets"])
@pytest.mark.parametrize("value", [b"1", b"18446744073709551615", "01", "", "-1", "1.5",
                                  "18446744073709551616", "1\x00hidden", "١"])
def test_noncanonical_counter64_rejected(integrity_database, column, value):
    with pytest.raises(IntegrityError), integrity_database.begin() as c:
        raw_insert(c, "interface_metrics", dict(device_id=1, collection_id=1, interface_id=1,
                                               collected_at=1, **{column: value}))


@pytest.mark.parametrize("value", ["0", "18446744073709551615", None])
def test_counter64_valid_text_storage(integrity_database, value):
    with integrity_database.begin() as c:
        raw_insert(c, "interface_metrics", dict(device_id=1, collection_id=1, interface_id=1,
                                               collected_at=1, in_octets=value, out_octets=value))
        stored = c.exec_driver_sql("SELECT in_octets,out_octets,typeof(in_octets) FROM interface_metrics").one()
        assert stored == (value, value, "null" if value is None else "text")


@pytest.mark.parametrize("table,column", [("interface_metrics", "operational_status"),
    ("syslog_messages", "severity"), ("syslog_messages", "facility"),
    ("users", "enabled"), ("devices", "monitoring_enabled"),
    ("monitoring_configurations", "icmp_enabled"), ("monitoring_configurations", "snmp_enabled")])
@pytest.mark.parametrize("value", [1.5, b"1", "invalid"])
def test_numeric_enum_storage_rejected(integrity_database, table, column, value):
    rows = {
        "interface_metrics": dict(device_id=1, collection_id=1, interface_id=1, collected_at=1),
        "syslog_messages": dict(received_at=1, source_address="192.0.2.1", raw_message="raw"),
        "users": dict(username="other", password_hash="hash", role_id=1),
        "devices": dict(name="new", ipv4_address=3),
        "monitoring_configurations": dict(device_id=1, icmp_interval_seconds=1, snmp_interval_seconds=1),
    }
    with pytest.raises(IntegrityError), integrity_database.begin() as c:
        raw_insert(c, table, {**rows[table], column: value})


@pytest.mark.parametrize("changes", [dict(status="OPEN", resolved_at=None),
    dict(status="ACKNOWLEDGED", resolved_at=None, acknowledged_at=11, acknowledged_by_id=1),
    dict(resolved_at=None), dict(resolved_at=21), dict(acknowledged_at=11, acknowledged_by_id=1)])
def test_resolved_alert_is_terminal(integrity_database, changes):
    engine = integrity_database
    with engine.begin() as c:
        c.execute(m.alerts.insert().values(id=1, device_id=1, transition_id=1, created_at=10,
                                         status="RESOLVED", resolved_at=20))
    with pytest.raises(IntegrityError, match="Cannot modify resolved alert lifecycle"), engine.begin() as c:
        c.execute(m.alerts.update().where(m.alerts.c.id == 1).values(**changes))
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT status,resolved_at,acknowledged_at FROM alerts WHERE id=1").one() == ("RESOLVED", 20, None)


def test_resolved_open_acknowledged_multistep_bypass(integrity_database):
    engine = integrity_database
    with engine.begin() as c:
        c.execute(m.alerts.insert().values(id=1, device_id=1, transition_id=1, created_at=10,
                                         status="RESOLVED", resolved_at=20))
    for changes in (dict(status="OPEN", resolved_at=None),
                    dict(status="ACKNOWLEDGED", acknowledged_at=12, acknowledged_by_id=1)):
        with pytest.raises(IntegrityError), engine.begin() as c:
            c.execute(m.alerts.update().where(m.alerts.c.id == 1).values(**changes))
    with engine.begin() as c:
        # Idempotent writes do not reopen or alter resolution metadata.
        c.execute(m.alerts.update().where(m.alerts.c.id == 1).values(status="RESOLVED", resolved_at=20))
        assert c.exec_driver_sql("SELECT status,resolved_at,acknowledged_by_id FROM alerts WHERE id=1").one() == ("RESOLVED", 20, None)
        assert c.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert c.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"


def test_sqlite_checks_and_trigger_exact_metadata_migration_parity(database, tmp_path):
    import re
    migrated, _ = database
    direct = create_sqlite_engine(tmp_path / "direct.sqlite")
    try:
        m.metadata.create_all(direct)
        def schema(engine):
            with engine.connect() as c:
                inspector = inspect(c)
                checks = {table: {row["name"]: re.sub(r"\s+", " ", row["sqltext"]).strip()
                                  for row in inspector.get_check_constraints(table)} for table in m.metadata.tables}
                triggers = {name: re.sub(r"\s+", " ", sql).strip() for name, sql in
                            c.exec_driver_sql("SELECT name,sql FROM sqlite_master WHERE type='trigger'")}
                return checks, triggers
        assert schema(migrated) == schema(direct)
    finally:
        direct.dispose()
