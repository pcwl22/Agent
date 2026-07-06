"""FastAPI application assembly."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers import evaluation, jobs, reports, rules, system

app = FastAPI(
    title="合同智能审查 Agent",
    description="上传商务合同,自动识别风险条款、缺失必备条款,输出带依据的审查报告。",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(system.router)
app.include_router(reports.router)
app.include_router(rules.router)
app.include_router(evaluation.router)
app.include_router(jobs.router)
