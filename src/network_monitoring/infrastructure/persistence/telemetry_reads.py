"""PB-14 short authorized snapshots with cooperative aggregate work guards."""
import time
from contextlib import contextmanager
from ipaddress import IPv4Address

from sqlalchemy import LargeBinary, cast, func, select
from sqlalchemy.exc import SQLAlchemyError

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.domain.permissions import Capability, roles_for
from network_monitoring.infrastructure.auth.authorization import authorize_session
from .models import devices


def timestamp_value(value, *, nullable=False):
    """Reject unsupported stored/read times; never repair or hide legacy values."""
    if value is None and nullable:
        return None
    if type(value) is not int or not 0 <= value <= 9223372036854775807:
        raise AuthFailure('storage_unavailable')
    return value


def clipped(column, cap):
    # Project bytes before Python materialization, including legacy embedded NUL.
    return func.substr(cast(column, LargeBinary), 1, cap+1)


def text_value(value, cap):
    if value is None: return None, False
    if not isinstance(value, bytes): raise AuthFailure('storage_unavailable')
    prefix = value[:cap]
    try:
        text = prefix.decode('utf-8')
    except UnicodeDecodeError as error:
        if error.end != len(prefix) or error.reason != 'unexpected end of data':
            raise AuthFailure('storage_unavailable') from None
        text = prefix[:error.start].decode('utf-8')
    return text, len(value) > cap


def device_columns():
    return [devices.c.id, clipped(devices.c.name, 512).label('name'),
            devices.c.ipv4_address, devices.c.deleted_at]


def public_device(row):
    name, truncated = text_value(row.name, 512)
    return dict(id=row.id, name=name, name_truncated=truncated,
                ipv4_address=str(IPv4Address(row.ipv4_address)),
                deleted_at=timestamp_value(row.deleted_at, nullable=True))


class ReadRepository:
    MAX_SECONDS = .250
    MAX_INSTRUCTIONS = 1000000
    PROGRESS_STEP = 1000

    def __init__(self, engine): self.engine = engine

    @contextmanager
    def snapshot(self, actor, clock, revisions):
        started = time.monotonic()
        instructions = 0
        def exceeded(): return time.monotonic()-started >= self.MAX_SECONDS
        def progress():
            nonlocal instructions
            instructions += self.PROGRESS_STEP
            return int(instructions >= self.MAX_INSTRUCTIONS or exceeded())
        try:
            with self.engine.connect() as c:
                native = c.connection.dbapi_connection
                native.set_progress_handler(progress, self.PROGRESS_STEP)
                try:
                    with c.begin():
                        if exceeded(): raise AuthFailure('storage_unavailable')
                        # Pin the SQLite snapshot before sampling authorization
                        # time. Otherwise a concurrent session touch can commit
                        # after clock() but before the first SELECT and appear
                        # to be future activity. Never authorize from that race.
                        revision = c.exec_driver_sql('SELECT version_num FROM alembic_version').scalar_one()
                        now = authorize_session(c, actor, lambda: timestamp_value(clock()),
                                                roles_for(Capability.READ_BUSINESS))
                        if revision not in revisions or exceeded(): raise AuthFailure('storage_unavailable')
                        yield c, now
                        if exceeded(): raise AuthFailure('storage_unavailable')
                finally:
                    native.set_progress_handler(None, 0)
            if exceeded(): raise AuthFailure('storage_unavailable')
        except SQLAlchemyError:
            raise AuthFailure('storage_unavailable') from None

    @staticmethod
    def device(c, device_id):
        row = c.execute(select(*device_columns()).where(devices.c.id == device_id)).one_or_none()
        if row is None: raise AuthFailure('device_not_found')
        return public_device(row)


def page_rows(c, statement, query, time_column, id_column, *, descending=False):
    order = (time_column.desc(), id_column.desc()) if descending else (time_column, id_column)
    statement = statement.order_by(*order)
    count = query.limit + 1
    if query.cursor_time is None:
        window = statement.where(time_column >= query.from_us, time_column <= query.to_us)
        rows = c.execute(window.limit(count)).all()
    else:
        # Equality lets SQLite seek on the timestamp and the implicit rowid
        # suffix. A tuple filter over the full window can scan the skipped rows.
        id_bound = id_column < query.cursor_id if descending else id_column > query.cursor_id
        tied = statement.where(time_column == query.cursor_time, id_bound)
        rows = c.execute(tied.limit(count)).all()
        remaining = count - len(rows)
        if remaining:
            if descending:
                adjacent = statement.where(time_column < query.cursor_time, time_column >= query.from_us)
            else:
                adjacent = statement.where(time_column > query.cursor_time, time_column <= query.to_us)
            rows.extend(c.execute(adjacent.limit(remaining)).all())
    return rows[:query.limit], len(rows) > query.limit
