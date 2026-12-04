"""Deterministic keyset work and the migrated SQLite encoding contract."""
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import sqlite3

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import event

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.telemetry_reads import ReadQuery
from network_monitoring.application.users import UserActor
from network_monitoring.infrastructure.persistence import telemetry_reads
from network_monitoring.infrastructure.persistence.database import _WriterConnection, create_sqlite_engine
from network_monitoring.infrastructure.persistence.sessions import SessionRepository, SessionStorageError
from network_monitoring.infrastructure.persistence.snmp_reads import SnmpReadRepository
from network_monitoring.infrastructure.persistence.syslog_reads import SyslogReadRepository


DIGEST = 'a' * 64
ACTOR = UserActor(1, DIGEST)
NOW = 1_000_000
SIZE = 140_000
TIE = 200_000
EARLIER, LATER = 400_001, 400_002


def migrated_database(path, encoding='UTF-8'):
    if encoding != 'UTF-8':
        # Initialize the file header before invoking the normal migration path.
        with closing(sqlite3.connect(path)) as c:
            c.execute(f"PRAGMA encoding='{encoding}'")
            c.execute('CREATE TABLE encoding_initializer (id INTEGER)')
            c.execute('DROP TABLE encoding_initializer')
    config = Config(str(Path(__file__).resolve().parents[1] / 'alembic.ini'))
    config.attributes['database_path'] = path
    command.upgrade(config, 'head')
    engine = create_sqlite_engine(path)
    with engine.begin() as c:
        c.exec_driver_sql("INSERT INTO roles (id, name) VALUES (1, 'Viewer')")
        c.exec_driver_sql("INSERT INTO users (id, username, role_id, password_hash) VALUES (1, 'viewer', 1, 'hash')")
    return engine


@pytest.fixture(scope='module')
def populated_keysets(tmp_path_factory):
    engine = migrated_database(tmp_path_factory.mktemp('pb14-keysets') / 'reads.sqlite')
    try:
        assert SessionRepository(engine).insert(DIGEST, 1, 'hash', NOW)
        with engine.begin() as c:
            c.exec_driver_sql("INSERT INTO devices (id, name, ipv4_address) VALUES (1, 'Router', 1)")
            c.exec_driver_sql('INSERT INTO network_interfaces (id, device_id, if_index) VALUES (1, 1, 1)')
            c.exec_driver_sql("""
                WITH RECURSIVE seq(n) AS (VALUES (1) UNION ALL SELECT n+1 FROM seq WHERE n < ?)
                INSERT INTO snmp_collections (id, device_id, collected_at, outcome)
                SELECT n, 1, n, 'SUCCESS' FROM seq WHERE n NOT IN (3, ?)
                UNION ALL SELECT ? + n, 1, ?, 'SUCCESS' FROM seq WHERE n NOT IN (3, ?)
                UNION ALL SELECT ?, 1, ? - 1, 'SUCCESS'
                UNION ALL SELECT ?, 1, ? + 1, 'SUCCESS'
                """, (SIZE, SIZE-2, TIE, TIE, SIZE-2, EARLIER, TIE, LATER, TIE))
            c.exec_driver_sql("""
                INSERT INTO interface_metrics (id, device_id, collection_id, interface_id, collected_at)
                SELECT id, 1, id, 1, collected_at FROM snmp_collections
                """)
            for offset, device_id, source, severity in [(0, 1, '192.0.2.1', 4), (500_000, None, '192.0.2.2', 5)]:
                c.exec_driver_sql("""
                    INSERT INTO syslog_messages
                        (id, device_id, received_at, source_address, raw_message, severity, parse_status)
                    SELECT id + ?, ?, collected_at, ?, 'event', ?, 'SUCCESS' FROM snmp_collections
                    """, (offset, device_id, source, severity))
        yield engine
    finally:
        engine.dispose()


@pytest.mark.parametrize('kind,filters,offset,index', [
    ('collections', {}, 0, 'ix_snmp_collections_device_time'),
    ('history', {}, 0, 'ix_interface_metrics_interface_time'),
    ('events', {'severity': 4}, 0, 'ix_syslog_messages_received_at'),
    ('events', {'source_address': '192.0.2.1', 'parse_status': 'SUCCESS'}, 0, 'ix_syslog_messages_source_time'),
    ('events', {'device_id': 1}, 0, 'ix_syslog_messages_device_time'),
    ('events', {'association': 'unlinked'}, 500_000, 'ix_syslog_messages_device_time'),
], ids=['collections', 'samples', 'syslog-time', 'syslog-source', 'syslog-device', 'syslog-unlinked'])
@pytest.mark.parametrize('ties', [False, True], ids=['distinct', 'ties'])
def test_deep_keyset_seeks_under_instruction_guard(populated_keysets, monkeypatch, kind, filters, offset, index, ties):
    engine = populated_keysets
    descending = kind == 'events'
    repo = SyslogReadRepository(engine) if descending else SnmpReadRepository(engine)
    key = 'samples' if kind == 'history' else kind
    if ties:
        start, end = TIE-1, TIE+1
        anchor = TIE+3 if descending else TIE+SIZE-2
        cursor_time = TIE
        expected = [TIE+2, TIE+1, EARLIER] if descending else [TIE+SIZE-1, TIE+SIZE, LATER]
        limit = 2
    else:
        start, end = 1, SIZE
        anchor = 3 if descending else SIZE-2
        cursor_time = anchor
        expected = [2, 1] if descending else [SIZE-1, SIZE]
        limit = 1

    # Keep the production VM guard and remove only wall-clock noise.
    monkeypatch.setattr(telemetry_reads, 'time', SimpleNamespace(monotonic=lambda: 0))
    instructions = []
    install_handler = _WriterConnection.set_progress_handler

    def track_progress(connection, progress, step):
        if progress is None:
            return install_handler(connection, None, step)
        instructions.append(0)

        def count():
            instructions[-1] += step
            return progress()

        return install_handler(connection, count, step)

    monkeypatch.setattr(_WriterConnection, 'set_progress_handler', track_progress)
    statements = []
    table = {'collections': 'snmp_collections', 'history': 'interface_metrics', 'events': 'syslog_messages'}[kind]

    def capture(c, cursor, sql, params, context, many):
        if sql.startswith('SELECT') and table in sql and 'ORDER BY' in sql:
            statements.append((sql, params))

    def retrieve(time, identifier, limit):
        query = ReadQuery(from_us=start, to_us=end, limit=limit, cursor_time=time,
                          cursor_id=identifier, **filters).validate(kind)
        try:
            return repo.retrieve(ACTOR, lambda: NOW, kind, 1, 1, None, query)
        except AuthFailure as error:
            pytest.fail(f'{error} after {instructions[-1]:,} SQLite instructions')

    expected = [identifier+offset for identifier in expected]
    event.listen(engine, 'before_cursor_execute', capture)
    try:
        page = retrieve(cursor_time, anchor+offset, limit)
        assert [row['id'] for row in page[key]] == expected[:limit]
        assert (page['from_us'], page['to_us']) == (start, end)
        time_field, id_field = ('before_received_at', 'before_id') if descending else ('after_collected_at', 'after_id')
        assert page['next_cursor'] == {time_field: TIE if ties else expected[limit-1]-offset, id_field: expected[limit-1]}
        cursor = page['next_cursor']
        page = retrieve(cursor[time_field], cursor[id_field], 1)
        assert [row['id'] for row in page[key]] == expected[limit:]
        assert page['next_cursor'] is None
    finally:
        event.remove(engine, 'before_cursor_execute', capture)

    assert len(instructions) == 2 and max(instructions) < telemetry_reads.ReadRepository.MAX_INSTRUCTIONS
    assert max(instructions) < 10_000
    assert statements
    with engine.connect() as c:
        plans = [' '.join(row[3] for row in c.exec_driver_sql('EXPLAIN QUERY PLAN '+sql, params))
                 for sql, params in statements]
    assert all(index in plan and 'TEMP B-TREE' not in plan for plan in plans)
    time_column = 'received_at' if descending else 'collected_at'
    tied_plans = [plan for (sql, _), plan in zip(statements, plans, strict=True)
                  if f'{table}.{time_column} = ?' in sql]
    assert len(tied_plans) == 2
    id_seek = 'rowid<?' if descending else 'rowid>?'
    assert all(id_seek in plan for plan in tied_plans)


@pytest.mark.parametrize('encoding', ['UTF-8', 'UTF-16le', 'UTF-16be'])
def test_migrated_database_encoding_and_session_storage(tmp_path, encoding):
    engine = migrated_database(tmp_path / 'encoding.sqlite', encoding)
    try:
        with engine.begin() as c:
            assert c.exec_driver_sql('PRAGMA encoding').scalar_one() == encoding
            digest_bytes = c.exec_driver_sql('SELECT length(CAST(? AS BLOB))', (DIGEST,)).scalar_one()
            assert digest_bytes == (64 if encoding == 'UTF-8' else 128)
        sessions = SessionRepository(engine)
        if encoding == 'UTF-8':
            assert sessions.insert(DIGEST, 1, 'hash', NOW)
        else:
            with pytest.raises(SessionStorageError, match='session_storage_unavailable'):
                sessions.insert(DIGEST, 1, 'hash', NOW)
            assert sessions.lookup(DIGEST) is None
    finally:
        engine.dispose()


@pytest.mark.parametrize('value,cap,expected', [
    ('abc', 3, 'abc'),
    ('abcd', 3, 'abc'),
    ('A\u0639', 3, 'A\u0639'),
    ('A\u0639', 2, 'A'),
    ('\x00\U0001f600', 5, '\x00\U0001f600'),
    ('\x00\U0001f600', 4, '\x00'),
])
def test_supported_utf8_projection_boundaries(value, cap, expected):
    stored = value.encode('utf-8')
    assert telemetry_reads.text_value(stored[:cap+1], cap) == (expected, len(stored) > cap)


def test_malformed_utf8_inside_projected_text_still_fails_closed():
    with pytest.raises(AuthFailure, match='storage_unavailable'):
        telemetry_reads.text_value(b'A\xffB', 3)
