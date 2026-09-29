"""
LLM 审查器 (DeepSeek)

职责:对规则引擎无法覆盖的"语义级"风险做判断 —— 表述是否模糊、
是否对我方不利、逻辑是否自洽等。这是规则引擎的补充,不是替代。

产品化的关键在于"把不可信的生成变成可信的结构":
  1. 强制模型输出 JSON,并用 pydantic (LLMReviewOutput) 校验
  2. 校验失败 -> 把错误回喂给模型重试 (self-correct),带次数上限
  3. 无 API key / 调用失败 -> 优雅降级,返回空结果而非崩溃
     (规则引擎的确定性结果始终可用,系统不因 LLM 不可用而瘫痪)

刻意让 LLM 只输出"判断内容"(见 models.LLMFinding),
system 字段(id / evidence 组装)由编排器补齐,不交给模型自由发挥。
"""
from __future__ import annotations

import json
import hashlib
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from app.cache.redis_client import get_runtime_cache
from app.llm.client import LLMClient
from app.llm.concurrency import (
    LLMConcurrencyLimiter,
    PROCESS_LLM_CONCURRENCY_LIMITER as _PROCESS_LLM_CONCURRENCY_LIMITER,
)
from app.llm.prompt import load_prompt
from .config import settings
from .logger import get_logger
from .metrics import (
    llm_cache_hits_total,
    llm_cache_misses_total,
    llm_call_duration_seconds,
    llm_calls_total,
    llm_tokens_total,
)
from .models import (
    Clause,
    Evidence,
    Finding,
    LLMReviewOutput,
    ReviewPerspective,
    ReviewStatus,
    SourceType,
)
from .review_roles import get_review_role, normalize_review_perspective, role_prompt_text
from .text_normalize import normalize_for_match

logger = get_logger(__name__)
_LLMConcurrencyLimiter = LLMConcurrencyLimiter  # compatibility for existing tests
PROMPT_VERSION = load_prompt("contract_review").version

# 送审预过滤:过短条款(标题行、落款、目录项)没有语义审查价值,
# 却各占一次完整调用;签署栏形态即使稍长也跳过。
_MIN_REVIEW_CHARS = 30
_SIGNATURE_BLOCK_RE = re.compile(
    r"^(?:甲|乙|丙|丁)方\s*[（(]?\s*(?:盖章|签章|签字|公章|授权代表)",
    re.MULTILINE,
)


def _should_review_clause(clause: Clause) -> bool:
    text = clause.text.strip()
    if len(text) < _MIN_REVIEW_CHARS:
        return False
    if len(text) < 120 and _SIGNATURE_BLOCK_RE.search(text):
        return False
    return True


# --------------------------------------------------------------------------- #
# 提示词
# --------------------------------------------------------------------------- #
_CONTRACT_PROMPT = load_prompt("contract_review")
SYSTEM_PROMPT = _CONTRACT_PROMPT.system
USER_PROMPT_TEMPLATE = _CONTRACT_PROMPT.user
RETRY_PROMPT_TEMPLATE = _CONTRACT_PROMPT.retry


class LLMReviewer:
    """DeepSeek 语义审查器,带结构化输出校验与自我修正。"""

    def __init__(
        self,
        tenant_id: str = "default",
        *,
        external_processing_policy: str | None = None,
    ) -> None:
        self._client = None
        self._tenant_id = tenant_id
        self._external_processing_policy = (
            external_processing_policy or settings.llm_policy_for_tenant(tenant_id)
        )
        if self._external_processing_policy not in {"allow_raw", "deny"}:
            raise ValueError("external_processing_policy must be allow_raw or deny")
        self._enabled = bool(settings.effective_llm_api_key) and (
            self._external_processing_policy == "allow_raw"
        )
        self._cache: OrderedDict[str, LLMReviewOutput] = OrderedDict()
        # 并发审查下保护缓存与客户端惰性初始化(LLM 调用本身在锁外进行,不串行化)
        self._cache_lock = threading.Lock()
        self._client_lock = threading.Lock()
        # 每工作线程记录最近一次调用的 token 用量,避免改动 _call_and_parse 的公开签名
        self._usage_local = threading.local()
        self._concurrency_limiter = _PROCESS_LLM_CONCURRENCY_LIMITER
        if not self._enabled and not settings.effective_llm_api_key:
            logger.warning(
                "未配置 LLM_API_KEY/DEEPSEEK_API_KEY,LLM 审查将跳过(规则引擎结果仍可用)。"
            )
        elif not self._enabled:
            logger.info(
                "租户 %s 的外部 LLM 策略为 %s，语义审查已禁用",
                tenant_id,
                self._external_processing_policy,
            )

    def _get_client(self):
        """惰性初始化共享模型适配器(线程安全,双重检查)。"""
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    self._client = LLMClient(tenant_id=self._tenant_id)
        return self._client

    # ------------------------------------------------------------------ #
    # 单条款审查(含自我修正循环)
    # ------------------------------------------------------------------ #
    def _call_and_parse(
        self, messages: list[dict]
    ) -> tuple[Optional[LLMReviewOutput], Optional[str]]:
        """调用一次模型并尝试解析。返回 (结果, 错误信息)。"""
        client = self._get_client()
        reply = client.invoke_messages(messages, LLMReviewOutput)
        self._usage_local.prompt_tokens = reply.prompt_tokens
        self._usage_local.completion_tokens = reply.completion_tokens
        if reply.parsed is not None:
            return reply.parsed, None
        # Keep the malformed answer in the self-correction context.
        messages.append({"role": "assistant", "content": reply.raw_text})
        return None, reply.error or "LLM output was empty"

    def review_clause(
        self,
        clause: Clause,
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    ) -> list[Finding]:
        """审查单个条款,返回组装好的 Finding 列表(公开签名保持不变)。"""
        findings, _ = self._review_clause_with_stats(clause, review_perspective)
        return findings

    def _review_clause_with_stats(
        self,
        clause: Clause,
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    ) -> tuple[list[Finding], dict]:
        """
        审查单个条款,同时返回可观测统计:
          retries   本条款触发的重试次数(输出校验失败后的额外调用)
          degraded  是否经重试后仍无有效输出 / 调用异常而被跳过
        """
        stats = {"retries": 0, "degraded": False, "prompt_tokens": 0, "completion_tokens": 0}
        if not self._enabled:
            return [], stats
        role = get_review_role(review_perspective)

        rendered = _CONTRACT_PROMPT.render({
            "perspective": role_prompt_text(role),
            "heading": clause.heading or "(无标题)",
            "text": clause.text,
        })
        messages = [
            {"role": "system", "content": str(rendered[0].content)},
            {"role": "user", "content": str(rendered[1].content)},
        ]

        cache_key = self._cache_key(clause, role.role_code)
        with self._cache_lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                self._cache.move_to_end(cache_key)
        if cached is not None:
            stats["cached"] = True
            llm_cache_hits_total.labels(tenant_id=self._tenant_id).inc()
            return self._assemble_findings(clause, cached, role.role_code, role.label), stats

        if self._shared_cache_enabled():
            try:
                payload = get_runtime_cache().get_json(self._shared_cache_key(cache_key))
                if payload is not None:
                    cached = LLMReviewOutput.model_validate(payload)
                    self._remember(cache_key, cached)
                    stats["cached"] = True
                    llm_cache_hits_total.labels(tenant_id=self._tenant_id).inc()
                    return self._assemble_findings(
                        clause, cached, role.role_code, role.label
                    ), stats
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM 共享缓存读取失败: %s", type(exc).__name__)

        llm_cache_misses_total.labels(tenant_id=self._tenant_id).inc()

        output: Optional[LLMReviewOutput] = None
        for attempt in range(settings.llm_max_retries + 1):
            call_started = time.perf_counter()
            call_status = "error"
            prompt_before = stats["prompt_tokens"]
            completion_before = stats["completion_tokens"]
            try:
                with self._concurrency_limiter.slot(self._tenant_id):
                    output, error = self._call_and_parse(messages)
                call_status = "success" if output is not None else "invalid"
            except Exception as e:  # 网络/超时/鉴权等(SDK 层瞬态重试已耗尽)
                logger.error("LLM 调用失败 (条款 %s): %s", clause.id, e)
                stats["degraded"] = True
                return [], stats  # 降级:该条款跳过 LLM 审查
            finally:
                self._collect_usage(stats)
                llm_calls_total.labels(
                    tenant_id=self._tenant_id,
                    model=settings.effective_llm_model,
                    status=call_status,
                ).inc()
                llm_call_duration_seconds.labels(
                    tenant_id=self._tenant_id,
                    model=settings.effective_llm_model,
                ).observe(time.perf_counter() - call_started)
                prompt_delta = stats["prompt_tokens"] - prompt_before
                completion_delta = stats["completion_tokens"] - completion_before
                if prompt_delta:
                    llm_tokens_total.labels(
                        tenant_id=self._tenant_id,
                        model=settings.effective_llm_model,
                        token_type="prompt",
                    ).inc(prompt_delta)
                if completion_delta:
                    llm_tokens_total.labels(
                        tenant_id=self._tenant_id,
                        model=settings.effective_llm_model,
                        token_type="completion",
                    ).inc(completion_delta)

            if output is not None:
                break

            stats["retries"] += 1
            logger.warning(
                "LLM 输出校验失败 (条款 %s, 第 %d 次): %s",
                clause.id,
                attempt + 1,
                error,
            )
            if attempt < settings.llm_max_retries:
                messages.append(
                    {
                        "role": "user",
                        "content": _CONTRACT_PROMPT.render_retry(error or "invalid output"),
                    }
                )

        if output is None:
            logger.error("条款 %s 经重试仍无法获得有效输出,跳过。", clause.id)
            stats["degraded"] = True
            return [], stats

        self._remember(cache_key, output)
        if self._shared_cache_enabled():
            try:
                get_runtime_cache().set_json(
                    self._shared_cache_key(cache_key),
                    output.model_dump(mode="json"),
                    ttl_seconds=settings.llm_cache_ttl_seconds,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM 共享缓存写入失败: %s", type(exc).__name__)
        return self._assemble_findings(clause, output, role.role_code, role.label), stats

    @staticmethod
    def _shared_cache_enabled() -> bool:
        return bool(
            settings.redis_url
            and settings.llm_cache_max_entries > 0
            and settings.llm_cache_ttl_seconds > 0
        )

    def _shared_cache_key(self, cache_key: str) -> str:
        tenant_hash = hashlib.sha256(self._tenant_id.encode("utf-8")).hexdigest()
        return f"llm_review:v1:{tenant_hash}:{cache_key}"

    def _remember(self, cache_key: str, output: LLMReviewOutput) -> None:
        with self._cache_lock:
            if settings.llm_cache_max_entries > 0:
                self._cache[cache_key] = output
                self._cache.move_to_end(cache_key)
                while len(self._cache) > settings.llm_cache_max_entries:
                    self._cache.popitem(last=False)

    def _collect_usage(self, stats: dict) -> None:
        """把线程本地记录的最近一次调用 token 用量并入 stats(取后清零,幂等)。"""
        stats["prompt_tokens"] = stats.get("prompt_tokens", 0) + getattr(
            self._usage_local, "prompt_tokens", 0
        )
        stats["completion_tokens"] = stats.get("completion_tokens", 0) + getattr(
            self._usage_local, "completion_tokens", 0
        )
        self._usage_local.prompt_tokens = 0
        self._usage_local.completion_tokens = 0

    @staticmethod
    def _cache_key(clause: Clause, role_code: str) -> str:
        payload = json.dumps(
            {
                "provider": "deepseek",
                "base_url": settings.effective_llm_base_url,
                "model": settings.effective_llm_model,
                "prompt_version": PROMPT_VERSION,
                "output_schema": "LLMReviewOutput/v1",
                "review_role": role_code,
                "heading": clause.heading or "",
                "text": clause.text,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _assemble_findings(
        self,
        clause: Clause,
        output: LLMReviewOutput,
        role_code: str = "neutral",
        role_label: str = "中立视角",
    ) -> list[Finding]:
        """把 LLM 的判断组装成系统 Finding,补齐 id / evidence 等系统字段。"""
        findings: list[Finding] = []
        for i, lf in enumerate(output.findings):
            quote, quote_valid, quote_status = _validated_quote(clause.text, lf.quote)
            findings.append(
                Finding(
                    id=f"{clause.id}-llm-{i + 1}",
                    finding_type=lf.finding_type,
                    risk_level=lf.risk_level,
                    title=lf.title,
                    detail=lf.detail,
                    suggestion=lf.suggestion,
                    clause_id=clause.id,
                    evidence=Evidence(
                        source_type=SourceType.LLM,
                        rule_id=None,
                        reference="由 AI 语义审查判断,建议人工复核确认。",
                        quote=quote,
                    ),
                    metadata={
                        "review_role": role_code,
                        "role_label": role_label,
                        "evidence_quote_valid": quote_valid,
                        "evidence_quote_status": quote_status,
                    },
                    review_status=ReviewStatus.PENDING,
                )
            )
        return findings

    # ------------------------------------------------------------------ #
    # 批量审查
    # ------------------------------------------------------------------ #
    def review_clauses(
        self,
        clauses: list[Clause],
        review_perspective: ReviewPerspective | str = ReviewPerspective.NEUTRAL,
    ) -> tuple[list[Finding], dict]:
        """
        审查多个条款。返回 (findings, 统计信息)。
        统计信息用于 trace,记录调用了多少条款、耗时等。

        LLM 调用是 I/O 密集,逐条款用线程池并发(上限 settings.llm_max_concurrency),
        把 N 条款的串行延迟压成约 N/并发数。结果按条款原顺序回填,保证可复现。
        """
        start = time.time()

        if not self._enabled or not clauses:
            return [], {
                "enabled": False,
                "external_processing_policy": self._external_processing_policy,
                "provider": "deepseek",
                "model": settings.effective_llm_model,
                "prompt_version": PROMPT_VERSION,
                "reviewed": 0,
                "skipped_clauses": 0,
                "budget_limited_clauses": 0,
                "cached_clauses": 0,
                "retries": 0,
                "degraded": False,
                "findings": 0,
                "invalid_evidence_quotes": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "duration_ms": 0.0,
            }

        perspective = _normalize_review_perspective(review_perspective)
        # 预过滤:标题行/落款/过短条款不送审,直接省掉整次调用
        all_eligible = [clause for clause in clauses if _should_review_clause(clause)]
        skipped = len(clauses) - len(all_eligible)
        budget = settings.llm_max_review_clauses
        eligible = all_eligible[:budget] if budget else []
        budget_limited = len(all_eligible) - len(eligible)
        if not eligible:
            return [], {
                "enabled": True,
                "external_processing_policy": self._external_processing_policy,
                "provider": "deepseek",
                "model": settings.effective_llm_model,
                "prompt_version": PROMPT_VERSION,
                "reviewed": 0,
                "skipped_clauses": skipped,
                "budget_limited_clauses": budget_limited,
                "cached_clauses": 0,
                "retries": 0,
                "degraded": budget_limited > 0,
                "findings": 0,
                "invalid_evidence_quotes": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "duration_ms": round((time.time() - start) * 1000, 1),
                "concurrency": 0,
                "review_perspective": perspective.value,
            }
        max_workers = max(1, min(settings.llm_max_concurrency, len(eligible)))
        results: list[tuple[list[Finding], dict]] = [([], {}) for _ in eligible]
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(self._review_clause_with_stats, clause, perspective): idx
                for idx, clause in enumerate(eligible)
            }
            for future in futures:
                idx = futures[future]
                try:
                    results[idx] = future.result()  # 按索引回填,保持条款顺序
                except Exception as e:  # noqa: BLE001
                    logger.exception("LLM 并发审查 worker 异常 (条款 %s): %s", eligible[idx].id, e)
                    results[idx] = ([], {"retries": 0, "degraded": True})

        all_findings: list[Finding] = []
        total_retries = 0
        degraded_clauses = 0
        cached_clauses = 0
        invalid_evidence_quotes = 0
        prompt_tokens = 0
        completion_tokens = 0
        for findings, stats in results:
            all_findings.extend(findings)
            invalid_evidence_quotes += sum(
                item.metadata.get("evidence_quote_valid") is False
                for item in findings
            )
            total_retries += stats.get("retries", 0)
            prompt_tokens += stats.get("prompt_tokens", 0)
            completion_tokens += stats.get("completion_tokens", 0)
            if stats.get("cached"):
                cached_clauses += 1
            if stats.get("degraded"):
                degraded_clauses += 1

        return all_findings, {
            "enabled": True,
            "external_processing_policy": self._external_processing_policy,
            "provider": "deepseek",
            "model": settings.effective_llm_model,
            "prompt_version": PROMPT_VERSION,
            "reviewed": len(eligible),
            "skipped_clauses": skipped,
            "budget_limited_clauses": budget_limited,
            "cached_clauses": cached_clauses,
            "retries": total_retries,
            # 有任一条款经重试仍失败即视为发生降级;同时给出降级条款数便于排查
            "degraded": degraded_clauses > 0 or budget_limited > 0,
            "degraded_clauses": degraded_clauses,
            "findings": len(all_findings),
            "invalid_evidence_quotes": invalid_evidence_quotes,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "duration_ms": round((time.time() - start) * 1000, 1),
            "concurrency": max_workers,
            "review_perspective": perspective.value,
        }


def _normalize_review_perspective(value: ReviewPerspective | str) -> ReviewPerspective:
    return normalize_review_perspective(value)


def _validated_quote(
    clause_text: str,
    quote: str | None,
) -> tuple[str | None, bool, str]:
    """校验 LLM 给出的证据 quote 确实出自条款原文。

    比对前两侧统一做全角→半角规范化 + casefold + 空白折叠:模型常把
    「２０％」引成「20%」,不做规范化会把真实证据误判为 not_in_clause
    而丢失定位。通过校验后返回模型原样的 quote(展示层保持模型引用)。
    """
    raw_quote = str(quote or "").strip()
    normalized_quote = _quote_match_form(raw_quote)
    if not normalized_quote:
        return None, False, "missing"
    if normalized_quote not in _quote_match_form(clause_text):
        return None, False, "not_in_clause"
    return raw_quote, True, "verified_substring"


def _quote_match_form(text: str) -> str:
    return " ".join(normalize_for_match(text).casefold().split())


def _perspective_prompt_text(perspective: ReviewPerspective) -> str:
    return role_prompt_text(get_review_role(perspective))
