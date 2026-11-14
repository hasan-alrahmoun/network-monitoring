"""P2: reject unsupported required times on the current constrained schema."""
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.telemetry_reads import ReadQuery
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.telemetry_reads import timestamp_value
from test_http_auth import setup_http, login
from test_user_management import env
from test_device_management import create
from test_telemetry_reads import telemetry, ROOT, PATHS


MAX_TIME = 9223372036854775807
MIN_TIME = -9223372036854775808


def stored_business(e):
    with e.rt.engine.connect() as c:
        # Session activity is existing auth behavior, separate from business data.
        assert c.exec_driver_sql('SELECT version_num FROM alembic_version').scalar_one() == '0007'
        assert c.exec_driver_sql('PRAGMA foreign_keys').scalar_one() == 1
        assert c.exec_driver_sql('PRAGMA ignore_check_constraints').scalar_one() == 0
        return {t.name: c.execute(select(t).order_by(*t.primary_key.columns)).all()
                for t in m.metadata.sorted_tables if t.name not in {'auth_sessions', 'users', 'roles'}}


def unavailable_then_healthy(e, path, healthy='/devices/2/snmp'):
    before = stored_business(e)
    failed = e.client.get(path)
    assert failed.status_code == 503
    assert failed.content == b'{"detail":"service_unavailable"}'
    assert failed.headers['cache-control'] == 'no-store'
    assert stored_business(e) == before
    assert e.client.get(healthy).status_code == 200
    assert stored_business(e) == before


@pytest.mark.parametrize('value', [-1, MIN_TIME])
def test_negative_syslog_event_detail_and_window_exclusion(telemetry, value):
    e = telemetry
    with Session(e.rt.engine) as session:
        session.add(m.SyslogMessage(id=9, received_at=value, source_address='192.0.2.50',
                                   raw_message='legacy fixture'))
        session.commit()
    unavailable_then_healthy(e, '/syslog-events/9', '/syslog-events/1')
    before = stored_business(e)
    invalid = e.client.get('/syslog-events?from_us=-1&to_us=0')
    assert invalid.status_code == 422 and invalid.json() == {'detail': 'invalid_request'}
    # Exclusion follows the declared window, not post-read row skipping.
    valid = e.client.get('/syslog-events?from_us=0&to_us=300')
    assert valid.status_code == 200 and 9 not in [r['id'] for r in valid.json()['events']]
    assert stored_business(e) == before


@pytest.mark.parametrize('outcome', ['SUCCESS', 'REQUEST_TIMEOUT'])
@pytest.mark.parametrize('value', [-1, MIN_TIME])
def test_negative_latest_collection_fails_before_age_or_skew(telemetry, value, outcome):
    e = telemetry
    with Session(e.rt.engine) as session:
        session.add(m.SNMPCollection(id=8, device_id=2, collected_at=value, outcome=outcome))
        session.commit()
    unavailable_then_healthy(e, '/devices/2/snmp', ROOT)
    unavailable_then_healthy(e, '/devices/2/snmp/interfaces', ROOT)


def test_negative_last_success_is_rejected_even_if_latest_attempt_is_valid(telemetry):
    e = telemetry
    with e.rt.engine.begin() as c:
        c.execute(m.snmp_collections.insert(), [
            dict(id=8, device_id=2, collected_at=MIN_TIME, outcome='SUCCESS'),
            dict(id=9, device_id=2, collected_at=10, outcome='REQUEST_TIMEOUT')])
    unavailable_then_healthy(e, '/devices/2/snmp', ROOT)


@pytest.mark.parametrize('value', [-1, MIN_TIME])
def test_negative_latest_interface_sample(telemetry, value):
    e = telemetry
    with e.rt.engine.begin() as c:
        c.execute(m.snmp_collections.insert().values(id=8, device_id=2, collected_at=value, outcome='SUCCESS'))
        c.execute(m.interfaces.insert().values(id=4, device_id=2, if_index=1))
        c.execute(m.metrics.insert().values(id=8, device_id=2, collection_id=8,
            interface_id=4, collected_at=value, administrative_status=1))
    unavailable_then_healthy(e, '/devices/2/snmp/interfaces/4', ROOT)
    history = e.client.get('/devices/2/snmp/interfaces/4/history?from_us=0&to_us=300')
    assert history.status_code == 200 and history.json()['samples'] == []


@pytest.mark.parametrize('path', PATHS)
def test_negative_nested_device_deletion_rejects_entire_result(telemetry, path):
    e = telemetry
    with e.rt.engine.begin() as c:
        c.execute(m.devices.update().where(m.devices.c.id == 1).values(deleted_at=-1))
    unavailable_then_healthy(e, path)


@pytest.mark.parametrize('suffix', ['', '/history?from_us=0&to_us=300'])
@pytest.mark.parametrize('value', [-1, MIN_TIME])
def test_negative_nested_retirement_rejects_detail_and_history(telemetry, suffix, value):
    e = telemetry
    with e.rt.engine.begin() as c:
        c.execute(m.interfaces.update().where(m.interfaces.c.id == 2).values(retired_at=value))
    unavailable_then_healthy(e, ROOT+'/interfaces/2'+suffix)


@pytest.mark.parametrize('value', [-1, MIN_TIME])
def test_negative_apply_time_is_not_turned_into_null_or_false_skew(telemetry, value):
    e = telemetry
    with e.rt.engine.begin() as c:
        # NULL last_checked_at is schema-valid; no constraint is disabled.
        c.execute(m.snmp_monitoring_state.update().where(m.snmp_monitoring_state.c.device_id == 1)
            .values(last_checked_at=None, last_applied_at=value))
    unavailable_then_healthy(e, ROOT)
    unavailable_then_healthy(e, ROOT+'/interfaces')


def test_bad_metadata_in_later_page_item_never_returns_partial_success(telemetry):
    e = telemetry
    with e.rt.engine.begin() as c:
        c.execute(m.devices.update().where(m.devices.c.id == 2).values(deleted_at=-1))
        c.execute(m.syslog_messages.insert().values(id=9, device_id=2, received_at=1,
            source_address='192.0.2.50', raw_message='later invalid metadata'))
    unavailable_then_healthy(e, '/syslog-events?from_us=0&to_us=300', ROOT)


@pytest.mark.parametrize('value', [0, MAX_TIME])
def test_collection_and_sample_boundaries_stay_exact(telemetry, value):
    e = telemetry
    with e.rt.engine.begin() as c:
        c.execute(m.snmp_collections.insert().values(id=8, device_id=2, collected_at=value, outcome='SUCCESS'))
        c.execute(m.interfaces.insert().values(id=4, device_id=2, if_index=1))
        c.execute(m.metrics.insert().values(id=8, device_id=2, collection_id=8,
            interface_id=4, collected_at=value, administrative_status=3))
    before = stored_business(e)
    summary = e.client.get('/devices/2/snmp').json()
    assert summary['latest_collection']['collected_at'] == value
    assert summary['last_successful_collection']['collected_at'] == value
    assert summary['clock_skew'] is (value > e.clock.now)
    assert summary['last_attempt_age_us'] == (None if value > e.clock.now else e.clock.now-value)
    assert summary['last_success_age_us'] == summary['last_attempt_age_us']
    for path in ('/devices/2/snmp/interfaces', '/devices/2/snmp/interfaces/4'):
        result = e.client.get(path)
        assert result.status_code == 200
        item = result.json()['interfaces'][0] if path.endswith('interfaces') else result.json()['interface']
        assert item['latest_sample']['collected_at'] == value
    for path, key in (('/devices/2/snmp/collections', 'collections'),
                      ('/devices/2/snmp/interfaces/4/history', 'samples')):
        result = e.client.get(path+f'?from_us={value}&to_us={value}')
        assert result.status_code == 200 and result.json()[key][0]['collected_at'] == value
    assert stored_business(e) == before


@pytest.mark.parametrize('value', [0, MAX_TIME])
def test_syslog_timestamp_boundaries_list_and_detail(telemetry, value):
    e = telemetry
    with e.rt.engine.begin() as c:
        c.execute(m.syslog_messages.insert().values(id=9, received_at=value,
            source_address='192.0.2.50', raw_message='boundary'))
    before = stored_business(e)
    detail = e.client.get('/syslog-events/9')
    page = e.client.get(f'/syslog-events?from_us={value}&to_us={value}')
    assert detail.status_code == page.status_code == 200
    assert detail.json()['received_at'] == page.json()['events'][0]['received_at'] == value
    assert stored_business(e) == before


@pytest.mark.parametrize('value', [0, MAX_TIME])
def test_nested_metadata_and_apply_time_boundaries(telemetry, value):
    e = telemetry
    with e.rt.engine.begin() as c:
        c.execute(m.devices.update().where(m.devices.c.id == 1).values(deleted_at=value))
        c.execute(m.interfaces.update().where(m.interfaces.c.id == 2).values(retired_at=value))
        c.execute(m.snmp_monitoring_state.update().where(m.snmp_monitoring_state.c.device_id == 1)
            .values(last_checked_at=None, last_applied_at=value))
    before = stored_business(e)
    summary = e.client.get(ROOT).json()
    assert summary['device']['deleted_at'] == summary['latest_applied_at_us'] == value
    assert summary['clock_skew'] is (value > e.clock.now)
    detail = e.client.get(ROOT+'/interfaces/2').json()
    assert detail['interface']['retired_at'] == detail['device']['deleted_at'] == value
    events = e.client.get('/syslog-events?from_us=0&to_us=300').json()['events']
    assert next(row for row in events if row['device'] is not None)['device']['deleted_at'] == value
    assert e.client.get('/syslog-events/1').json()['device']['deleted_at'] == value
    assert stored_business(e) == before


@pytest.mark.parametrize('delta', [-1, 0, 1])
def test_valid_older_equal_newer_times_keep_age_and_skew_semantics(telemetry, delta):
    e = telemetry; value = e.clock.now+delta
    with e.rt.engine.begin() as c:
        c.execute(m.snmp_collections.insert().values(id=8, device_id=2, collected_at=value, outcome='SUCCESS'))
    before = stored_business(e)
    result = e.client.get('/devices/2/snmp')
    assert result.status_code == 200
    page = result.json()
    assert page['last_attempt_age_us'] == page['last_success_age_us'] == (None if delta > 0 else -delta)
    assert page['clock_skew'] is (delta > 0)
    assert stored_business(e) == before


@pytest.mark.parametrize('value', [-1, MIN_TIME, MAX_TIME+1, True, 1.0, None])
def test_invalid_native_read_clock_fails_and_recovers(telemetry, value):
    e = telemetry; before = stored_business(e)
    with pytest.raises(AuthFailure, match='^storage_unavailable$'):
        e.rt.telemetry_reads.snmp.retrieve(e.actor, lambda: value, 'summary', 1, None, None, ReadQuery())
    assert e.client.get(ROOT).status_code == 200
    assert stored_business(e) == before


@pytest.mark.parametrize('value', [-1, MAX_TIME+1])
def test_invalid_server_clock_is_generic_http_503(telemetry, value):
    e = telemetry; before = stored_business(e); original = e.clock.now
    e.clock.now = value
    try:
        result = e.client.get('/syslog-events/1')
        assert result.status_code == 503 and result.content == b'{"detail":"service_unavailable"}'
    finally:
        e.clock.now = original
    assert e.client.get('/syslog-events/1').status_code == 200
    assert stored_business(e) == before


def test_read_at_zero_is_not_treated_as_missing(setup_http):
    client, app, rt, clock = setup_http()
    clock.now = 0
    assert login(client).status_code == 200
    result = client.get('/syslog-events?from_us=0&to_us=0')
    assert result.status_code == 200 and result.json()['read_at_us'] == 0


@pytest.mark.parametrize('value', [0, MAX_TIME])
def test_exact_timestamp_type_boundary(value):
    # A session cannot remain unexpired at MAX_TIME (expiry must be greater).
    # Test the full representable read-time range without weakening auth policy.
    assert timestamp_value(value) == value
