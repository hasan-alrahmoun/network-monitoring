"""Application composition root."""

import os

from fastapi import FastAPI

from network_monitoring.presentation.routes import router


def create_app() -> FastAPI:
    """Build an independent application instance without external side effects."""
    app = FastAPI(
        title=os.getenv("NM_APP_NAME", "Network Monitoring & Alert Management System"),
        version="0.1.0",
    )
    app.include_router(router)
    return app
