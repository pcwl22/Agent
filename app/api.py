"""FastAPI application assembly."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from app.config import settings
from app.dependencies import close_store
from app.logger import get_logger
from app.routers import evaluation, identity, iterations, jobs, reports, rules, system

logger = get_logger("api")

settings.validate_security()
if settings.is_production and settings.job_run_inline:
    logger.warning(
        "生产环境正在使用 JOB_RUN_INLINE=true：任务重试依赖进程内定时器,"
        "进程重启会丢失待重试任务;推荐设置 JOB_RUN_INLINE=false 并运行独立"
        " worker(python -m app.worker)。"
    )

@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        yield
    finally:
        close_store()


app = FastAPI(
    title="合同智能审查 Agent",
    description="上传商务合同,自动识别风险条款、缺失必备条款,输出带依据的审查报告。",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key", "Idempotency-Key"],
    allow_credentials=True,
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

app.include_router(system.router)
app.include_router(identity.router)
app.include_router(reports.router)
app.include_router(rules.router)
app.include_router(evaluation.router)
app.include_router(iterations.router)
app.include_router(jobs.router)
