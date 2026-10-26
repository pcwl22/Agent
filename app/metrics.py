"""Prometheus metrics for observability.

集成 prometheus_client,导出核心业务和基础设施指标。
生产环境通过 /metrics 端点供 Prometheus 抓取。
"""
from __future__ import annotations

import sys

from prometheus_client import Counter, Histogram, Gauge, Info

# HTTP 请求指标
http_requests_total = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status_code", "tenant_id"],
)

http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "endpoint", "tenant_id"],
    buckets=(0.01, 0.05, 0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0),
)

# LLM 调用指标
llm_calls_total = Counter(
    "llm_calls_total",
    "Total LLM API calls",
    ["tenant_id", "model", "status"],  # status: success, error, degraded
)

llm_call_duration_seconds = Histogram(
    "llm_call_duration_seconds",
    "LLM API call duration in seconds",
    ["tenant_id", "model"],
    buckets=(0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0),
)

llm_tokens_total = Counter(
    "llm_tokens_total",
    "Total LLM tokens consumed",
    ["tenant_id", "model", "token_type"],  # token_type: prompt, completion
)

llm_cache_hits_total = Counter(
    "llm_cache_hits_total",
    "LLM cache hits",
    ["tenant_id"],
)

llm_cache_misses_total = Counter(
    "llm_cache_misses_total",
    "LLM cache misses",
    ["tenant_id"],
)

# 合同审查指标
contract_reviews_total = Counter(
    "contract_reviews_total",
    "Total contract reviews",
    ["tenant_id", "perspective", "status"],  # status: complete, degraded, failed
)

contract_review_duration_seconds = Histogram(
    "contract_review_duration_seconds",
    "Contract review end-to-end duration",
    ["tenant_id", "perspective"],
    buckets=(1.0, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0),
)

findings_per_review = Histogram(
    "findings_per_review",
    "Number of findings per contract review",
    ["tenant_id", "risk_level"],  # risk_level: high, medium, low, info
    buckets=(0, 1, 2, 5, 10, 20, 50, 100),
)

# 后台任务指标
job_queue_size = Gauge(
    "job_queue_size",
    "Number of queued jobs",
    ["tenant_id", "status"],  # status: queued, running, dead_letter
)

job_processing_duration_seconds = Histogram(
    "job_processing_duration_seconds",
    "Job processing duration",
    ["tenant_id", "status"],  # status: completed, failed
    buckets=(1.0, 10.0, 30.0, 60.0, 300.0, 600.0),
)

job_retries_total = Counter(
    "job_retries_total",
    "Total job retries",
    ["tenant_id"],
)

# 数据库连接池指标
db_pool_connections_total = Gauge(
    "db_pool_connections_total",
    "Total database pool connections",
    ["state"],  # state: idle, active
)

db_transaction_duration_seconds = Histogram(
    "db_transaction_duration_seconds",
    "Database connection transaction context duration",
    ["operation", "tenant_id"],
    buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1.0, 5.0, 10.0),
)

db_pool_timeouts_total = Counter(
    "db_pool_timeouts_total",
    "Database pool connection timeout errors",
)

# 规则引擎指标
rule_executions_total = Counter(
    "rule_executions_total",
    "Total rule executions",
    ["tenant_id", "rule_id", "matched"],  # matched: true, false
)

rule_engine_duration_seconds = Histogram(
    "rule_engine_duration_seconds",
    "Rule engine execution duration",
    ["tenant_id"],
    buckets=(0.01, 0.05, 0.1, 0.5, 1.0, 2.0, 5.0),
)

# 同步审查准入（背压）指标
review_inflight = Gauge(
    "review_inflight",
    "Synchronous reviews currently executing in this process",
)

review_admission_rejections_total = Counter(
    "review_admission_rejections_total",
    "Synchronous reviews rejected because the concurrency budget was full",
)

# 认证指标
auth_attempts_total = Counter(
    "auth_attempts_total",
    "Total authentication attempts",
    ["method", "status"],  # method: api_key, session; status: success, failure
)

rate_limit_blocks_total = Counter(
    "rate_limit_blocks_total",
    "Total rate limit blocks",
    ["limiter_type"],  # limiter_type: login, api
)

# 应用信息
app_info = Info(
    "app",
    "Application version and environment",
)

# 启动时设置应用信息
def init_app_info(version: str, environment: str) -> None:
    """Initialize application metadata metrics."""
    app_info.info({
        "version": version,
        "environment": environment,
        "python_version": sys.version.split()[0],
    })
