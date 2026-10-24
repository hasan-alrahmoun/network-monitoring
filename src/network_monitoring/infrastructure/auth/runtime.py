"""Lifespan-owned P1-P3 composition and a read-only HTTP display adapter."""
import asyncio
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from network_monitoring.application.auth import Authentication
from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.login_admission import LoginAdmission
from network_monitoring.application.users import UserManagement
from network_monitoring.application.devices import DeviceManagement
from network_monitoring.application.alerts import AlertManagement
from network_monitoring.application.icmp_history import IcmpHistory
from network_monitoring.infrastructure.persistence.icmp_history import IcmpHistoryRepository
from network_monitoring.infrastructure.persistence.alerts import AlertRepository
from network_monitoring.application.monitoring import MonitoringSettings
from network_monitoring.application.icmp_scheduler import IcmpScheduler
from network_monitoring.infrastructure.icmp_runtime import ProbeProcesses,SchedulerLease
from network_monitoring.infrastructure.persistence.monitoring import MonitoringRepository
from network_monitoring.infrastructure.persistence.devices import DeviceRepository
from network_monitoring.infrastructure.persistence.users import UserRepository
from network_monitoring.infrastructure.auth.adapters import PasswordAdapter, StoreAdapter
from network_monitoring.infrastructure.auth.crypto import CryptoProofs
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.models import users
from network_monitoring.infrastructure.security.hash_executor import HashExecutor
from network_monitoring.infrastructure.security.passwords import Argon2Passwords


@dataclass
class AuthRuntime:
    settings: object
    auth: Authentication
    engine: object
    executor: HashExecutor
    database_executor: DatabaseExecutor
    users: UserManagement
    devices: DeviceManagement
    alerts: AlertManagement
    icmp_history: IcmpHistory
    monitoring: object = None

    async def aclose(self):
        try:
            try:
                if self.monitoring is not None:await self.monitoring.aclose()
            finally:await self.database_executor.aclose()
        finally:
            try:
                await self.executor.aclose()
            finally:
                self.engine.dispose()

    def username(self, user_id):
        # Display data only, not a second authorization grant. The committed P2
        # principal describes authorization at its transaction's check.
        try:
            with self.engine.begin() as c:
                value = c.scalar(select(users.c.username).where(users.c.id == user_id))
            if value is None:
                raise AuthFailure('unauthenticated')
            return value
        except SQLAlchemyError:
            raise AuthFailure('storage_unavailable') from None


def open_engine(path):
    if path is None or not Path(path).is_file():
        raise RuntimeError('invalid_database_configuration')
    engine = create_sqlite_engine(path)
    try:
        with engine.connect() as c:
            if c.exec_driver_sql('SELECT version_num FROM alembic_version').scalar_one() not in {'0002','0003'}:
                raise RuntimeError('invalid_database_revision')
            c.exec_driver_sql('SELECT token_digest FROM auth_sessions LIMIT 0')
    except Exception:
        engine.dispose()
        raise RuntimeError('invalid_database_configuration') from None
    return engine


async def build_runtime(settings, engine, *, clock=None,monitoring_settings=None):
    executor = database_executor = rt = None
    try:
        database_executor = DatabaseExecutor()
        executor = HashExecutor()
        passwords = await asyncio.to_thread(Argon2Passwords)
        kwargs = {'clock': clock} if clock is not None else {}
        auth = Authentication(StoreAdapter(engine), PasswordAdapter(passwords, executor),
                              LoginAdmission(settings.secret), CryptoProofs(settings.secret),
                              db_work=database_executor.run, **kwargs)
        rt=AuthRuntime(settings, auth, engine, executor, database_executor,
                           UserManagement(auth, UserRepository(engine)),
                           DeviceManagement(auth, DeviceRepository(engine)),
                           AlertManagement(auth, AlertRepository(engine)),
                           IcmpHistory(auth, IcmpHistoryRepository(engine)))
        monitoring_settings=monitoring_settings or MonitoringSettings()
        if monitoring_settings.enabled:
            def check_revision():
                with engine.connect() as c:
                    if c.exec_driver_sql('SELECT version_num FROM alembic_version').scalar_one()!='0003':
                        raise RuntimeError('monitoring_revision_required')
            await database_executor.run(check_revision)
            rt.monitoring=IcmpScheduler(MonitoringRepository(engine),database_executor.run,
                ProbeProcesses(monitoring_settings),SchedulerLease(engine.url.database),monitoring_settings,auth._now)
            await rt.monitoring.start()
        return rt
    except BaseException:
        if rt is not None:
            await rt.aclose()
            raise
        try:
            if database_executor is not None:
                await database_executor.aclose()
        finally:
            if executor is not None:
                await executor.aclose()
        raise
