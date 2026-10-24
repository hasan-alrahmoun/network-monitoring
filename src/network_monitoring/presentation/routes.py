"""Minimal startup probe; does not check monitored devices or dependencies."""

from fastapi import APIRouter,Request
from starlette.responses import JSONResponse

router = APIRouter()


@router.get("/health", tags=["health"])
def health(request: Request):
    monitor=request.app.state.auth_runtime.monitoring
    if monitor is not None and monitor.failed:
        return JSONResponse({'status':'unavailable'},status_code=503)
    return {"status": "ok"}
