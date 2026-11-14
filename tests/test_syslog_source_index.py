"""Additive index migration, rollback, actual projected plans and keyset ties."""
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
import pytest
from sqlalchemy import event, tuple_
from sqlalchemy.engine import Engine

from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.syslog_reads import SyslogReadRepository
from test_telemetry_reads import telemetry
from test_user_management import env
from test_http_auth import setup_http

NAME = 'ix_syslog_messages_source_time'


def test_populated_upgrade_downgrade_and_atomic_failure(tmp_path):
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.attributes['database_path']=tmp_path/'index.sqlite'
    command.upgrade(cfg,'0006')
    engine=create_sqlite_engine(cfg.attributes['database_path'])
    try:
        with engine.begin() as c:
            c.execute(m.syslog_messages.insert(),[dict(id=i,received_at=i//3,
                source_address='192.0.2.1',parse_status='UNKNOWN',raw_message='legacy',raw_bytes=None)
                for i in range(1,301)])
        def snapshot():
            with engine.connect() as c:
                return c.exec_driver_sql('SELECT * FROM syslog_messages ORDER BY id').all()
        before=snapshot()
        def fail(c,cu,sql,params,context,many):
            if sql.startswith('UPDATE alembic_version') and "'0007'" in sql:
                raise RuntimeError('index-version-failure')
        event.listen(Engine,'before_cursor_execute',fail)
        try:
            with pytest.raises(RuntimeError,match='index-version-failure'):command.upgrade(cfg,'0007')
        finally:event.remove(Engine,'before_cursor_execute',fail)
        with engine.connect() as c:
            assert c.exec_driver_sql('SELECT version_num FROM alembic_version').scalar_one()=='0006'
            assert c.exec_driver_sql('SELECT name FROM sqlite_master WHERE name=?',(NAME,)).all()==[]
        command.upgrade(cfg,'head')
        with engine.connect() as c:
            assert compare_metadata(MigrationContext.configure(c),m.metadata)==[]
            assert [r[2] for r in c.exec_driver_sql(f'PRAGMA index_info({NAME})')]==['source_address','received_at']
        assert snapshot()==before
        command.downgrade(cfg,'0006')
        assert snapshot()==before
        with engine.connect() as c:
            assert c.exec_driver_sql('SELECT name FROM sqlite_master WHERE name=?',(NAME,)).all()==[]
        command.upgrade(cfg,'head')
        with engine.connect() as c:
            assert c.exec_driver_sql('PRAGMA integrity_check').scalar_one()=='ok'
            assert c.exec_driver_sql('PRAGMA foreign_key_check').all()==[]
    finally:engine.dispose()


def test_real_http_ties_filters_and_projected_plan(telemetry):
    e=telemetry
    url='/syslog-events?from_us=0&to_us=300&source_address=127.0.0.1&limit=1'
    seen=[]; cursor=''
    while True:
        response=e.client.get(url+cursor); assert response.status_code==200,response.text
        data=response.json();seen.extend(r['id'] for r in data['events'])
        if not data['next_cursor']:break
        from urllib.parse import urlencode
        cursor='&'+urlencode(data['next_cursor'])
    assert seen==[3,2,1]
    from urllib.parse import urlencode
    first=e.client.get(url+'&severity=unknown').json()
    assert [r['id'] for r in first['events']]==[3]
    second=e.client.get(url+'&severity=unknown&'+urlencode(first['next_cursor'])).json()
    assert [r['id'] for r in second['events']]==[2]
    for query,ids in [('severity=0',[1]),('severity=unknown',[3,2]),('association=unlinked',[2]),('parse_status=FAILED',[2])]:
        response=e.client.get(url.replace('limit=1','limit=100')+'&'+query)
        assert response.status_code==200,response.text
        assert [r['id'] for r in response.json()['events']]==ids
    assert e.client.get(url.replace('127.0.0.1','203.0.113.250')).json()['events']==[]
    repo=SyslogReadRepository(e.rt.engine)
    statement=repo.statement().where(m.syslog_messages.c.source_address=='203.0.113.250',
        m.syslog_messages.c.received_at>=0,m.syslog_messages.c.received_at<=300).order_by(
        m.syslog_messages.c.received_at.desc(),m.syslog_messages.c.id.desc()).limit(101)
    with e.rt.engine.connect() as c:
        sql=str(statement.compile(c,compile_kwargs={'literal_binds':True}))
        plans=' '.join(r[3] for r in c.exec_driver_sql('EXPLAIN QUERY PLAN '+sql))
        assert NAME in plans and 'TEMP B-TREE' not in plans
        cursor_statement=statement.where(m.syslog_messages.c.severity.is_(None),
            tuple_(m.syslog_messages.c.received_at,m.syslog_messages.c.id)<tuple_(200,3))
        sql=str(cursor_statement.compile(c,compile_kwargs={'literal_binds':True}))
        plans=' '.join(r[3] for r in c.exec_driver_sql('EXPLAIN QUERY PLAN '+sql))
        assert NAME in plans and 'TEMP B-TREE' not in plans
