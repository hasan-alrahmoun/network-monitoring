"""Application composition root. The supported launcher owns raw-peer transport."""
from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, Request, Depends
from fastapi.exceptions import RequestValidationError

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.infrastructure.auth.runtime import build_runtime, open_engine
from network_monitoring.infrastructure.security.config import SecuritySettings
from network_monitoring.presentation.routes import router as health_router
from network_monitoring.presentation.users import router as users_router
from network_monitoring.presentation.devices import router as devices_router
from network_monitoring.presentation.alerts import router as alerts_router
from network_monitoring.presentation.icmp_history import router as icmp_history_router
from network_monitoring.presentation.snmp import router as snmp_router
from network_monitoring.presentation.syslog import router as syslog_router
from network_monitoring.presentation.workspace import router as workspace_router
from network_monitoring.presentation.auth import router as auth_router, map_failure, require_declared_policy
from network_monitoring.presentation.security import SecurityBoundary, HTTPAuthError, error_response


# Internal capability passed only by the checked launcher or explicit ASGI tests.
RAW_PEER_CONTRACT = object()


def create_app(*, settings=None, database_path=None, clock=None, transport_contract=None,monitoring_settings=None,snmp_settings=None,snmp_vault=None,syslog_settings=None) -> FastAPI:
    environ = dict(os.environ)
    environ.pop('NM_SNMP_VAULT_KEY', None)
    docs = (settings.docs_enabled if settings is not None else
            environ.get('NM_AUTH_MODE') == 'local-development' and environ.get('NM_AUTH_DOCS') == 'true')

    @asynccontextmanager
    async def lifespan(app):
        validated = settings if settings is not None else SecuritySettings.from_environment(environ)
        if transport_contract is not RAW_PEER_CONTRACT:
            raise RuntimeError('raw_peer_launcher_required')
        engine = open_engine(database_path if database_path is not None else environ.get('NM_DATABASE_PATH'))
        rt = None
        try:
            rt = await build_runtime(validated, engine, clock=clock,monitoring_settings=monitoring_settings,
                                     snmp_settings=snmp_settings,snmp_vault=snmp_vault,syslog_settings=syslog_settings)
            app.state.auth_runtime = rt
            yield
        finally:
            if rt is not None:
                await rt.aclose()
            else:
                engine.dispose()

    app = FastAPI(title=environ.get('NM_APP_NAME', 'Network Monitoring & Alert Management System'),
        version='0.1.0', lifespan=lifespan, redirect_slashes=False,
        dependencies=[Depends(require_declared_policy)],
        docs_url='/docs' if docs else None, redoc_url='/redoc' if docs else None,
        openapi_url='/openapi.json' if docs else None)
    app.add_middleware(SecurityBoundary, runtime=lambda: app.state.auth_runtime)
    app.include_router(health_router)
    app.include_router(workspace_router)
    app.include_router(auth_router)
    app.include_router(users_router)
    app.include_router(devices_router)
    app.include_router(alerts_router)
    app.include_router(icmp_history_router)
    app.include_router(snmp_router)
    app.include_router(syslog_router)

    @app.exception_handler(HTTPAuthError)
    async def http_auth_error(request: Request, error):
        return error_response(error, app.state.auth_runtime.settings)

    @app.exception_handler(AuthFailure)
    async def auth_failure(request: Request, error):
        return error_response(map_failure(error), app.state.auth_runtime.settings)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error):
        return error_response(HTTPAuthError(422, 'invalid_request'), app.state.auth_runtime.settings)

    return app
