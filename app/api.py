"""FastAPI application assembly."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, PlainTextResponse

from app.config import settings
from app.auth import ActorContext, require_scopes
from app.dependencies import close_store, get_store
from app.logger import get_logger
from app.middleware import MetricsMiddleware
from app.routers import contracts, evaluation, identity, iterations, jobs, reports, rules, system, tasks
from app.request_context import (
    RequestContext,
    reset_request_context,
    resolve_request_id,
    set_request_context,
)
from app.version import current_version
from app.services.exceptions import JobCapacityError, JobAdmissionUnavailableError

logger = get_logger("api")

settings.validate_security()

@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        # 初始化应用信息指标
        from app.metrics import init_app_info
        init_app_info(version=current_version(), environment=settings.app_environment)

        get_store()
        yield
    finally:
        close_store()


app = FastAPI(
    title="合同智能审查 Agent",
    description="上传商务合同,自动识别风险条款、缺失必备条款,输出带依据的审查报告。",
    version=current_version(),
    lifespan=lifespan,
)


@app.exception_handler(JobCapacityError)
async def job_capacity_handler(_request: Request, exc: JobCapacityError):
    return JSONResponse(status_code=429, headers={"Retry-After": str(exc.retry_after_seconds)}, content={
        "code": "job_queue_full", "detail": str(exc), "retry_after_seconds": exc.retry_after_seconds,
    })


@app.exception_handler(JobAdmissionUnavailableError)
async def job_admission_unavailable_handler(_request: Request, exc: JobAdmissionUnavailableError):
    return JSONResponse(status_code=503, content={"code": "job_admission_unavailable", "detail": str(exc)})

# Prometheus metrics 中间件 (在 CORS 之前,确保能收集所有请求)
app.add_middleware(MetricsMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key", "Idempotency-Key", "X-Request-ID"],
    allow_credentials=True,
    expose_headers=["X-Request-ID", "Retry-After"],
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    request_id = resolve_request_id(request.headers.get("X-Request-ID"))
    token = set_request_context(
        RequestContext(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
        )
    )
    try:
        origin = request.headers.get("origin")
        if (
            origin
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and origin not in settings.cors_origins
        ):
            response = JSONResponse(
                status_code=403,
                content={"detail": "请求来源不被允许"},
            )
            response.headers["X-Request-ID"] = request_id
            return response
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        reset_request_context(token)

def _require_metrics_reader(
    actor: ActorContext = Depends(require_scopes("metrics:read")),
) -> ActorContext:
    if actor.auth_method == "development_auth_disabled":
        raise HTTPException(status_code=401, detail="Metrics 需要显式监控凭证")
    return actor


@app.get(
    "/metrics",
    response_class=PlainTextResponse,
    dependencies=[Depends(_require_metrics_reader)],
)
def metrics() -> Response:
    """Export metrics only to an authenticated internal scraper."""
    from prometheus_client import REGISTRY, generate_latest
    return Response(content=generate_latest(REGISTRY), media_type="text/plain; charset=utf-8")

app.include_router(system.router)
app.include_router(identity.router)
app.include_router(reports.router)
app.include_router(contracts.router)
app.include_router(tasks.router)
app.include_router(rules.router)
app.include_router(evaluation.router)
app.include_router(iterations.router)
app.include_router(jobs.router)
