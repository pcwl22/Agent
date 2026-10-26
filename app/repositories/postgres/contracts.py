"""Contract records, task links and per-agent execution records."""

from __future__ import annotations

from typing import Any

from app.contract_records import AgentExecutionRecord, ContractRecord
from app.models import ReviewJob
from app.pagination import decode_cursor, encode_cursor


class ContractMixin:
    """Contract records, task links and per-agent execution records."""

    def _create_contract(self, contract: ContractRecord) -> None:
        if contract.tenant_id != self.tenant_id:
            raise ValueError("contract tenant mismatch")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO contracts (contract_id, tenant_id, user_id, filename, "
                    "contract_type, status, file_path, sha256, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        contract.contract_id,
                        contract.tenant_id,
                        contract.user_id,
                        contract.filename,
                        contract.contract_type,
                        contract.status,
                        contract.file_path,
                        contract.sha256,
                        contract.created_at,
                    ),
                )

    def _get_contract(self, contract_id: str) -> ContractRecord | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT contract_id, tenant_id, user_id, filename, contract_type, "
                    "status, file_path, sha256, created_at FROM contracts WHERE contract_id = %s",
                    (contract_id,),
                )
                row = cur.fetchone()
        return (
            ContractRecord.model_validate(dict(zip(ContractRecord.model_fields, row)))
            if row
            else None
        )

    def _link_contract_task(self, contract_id: str, task_id: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO contract_task_links (task_id, tenant_id, contract_id) "
                    "VALUES (%s, %s, %s)",
                    (task_id, self.tenant_id, contract_id),
                )

    def _get_contract_for_task(self, task_id: str) -> str | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT contract_id FROM contract_task_links WHERE task_id = %s",
                    (task_id,),
                )
                row = cur.fetchone()
        return str(row[0]) if row else None

    def _list_contracts(
        self, *, limit: int = 100, cursor: str | None = None
    ) -> dict[str, Any]:
        page_limit = max(1, min(int(limit), 200))
        position = decode_cursor(cursor)
        query = """
            SELECT c.contract_id, c.filename, c.contract_type,
                CASE WHEN latest.status = 'succeeded' THEN 'completed'
                     WHEN latest.status IN ('queued', 'running') THEN 'reviewing'
                     WHEN latest.status IN ('failed', 'dead_letter') THEN 'failed'
                     ELSE c.status END,
                c.created_at, latest.job_id, latest.status, latest.report_id
            FROM contracts c
            LEFT JOIN LATERAL (
                SELECT j.job_id, j.status, j.report_id
                FROM contract_task_links l JOIN review_jobs j
                    ON j.job_id = l.task_id AND j.tenant_id = l.tenant_id
                WHERE l.contract_id = c.contract_id AND l.tenant_id = c.tenant_id
                ORDER BY j.created_at DESC, j.job_id DESC LIMIT 1
            ) latest ON true
        """
        params: list[Any] = []
        if position is not None:
            query += " WHERE (c.created_at, c.contract_id) < (%s::timestamptz, %s)"
            params.extend(position)
        query += " ORDER BY c.created_at DESC, c.contract_id DESC LIMIT %s"
        params.append(page_limit + 1)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(query, tuple(params))
                rows = cur.fetchall()
        visible = rows[:page_limit]
        return {
            "items": [
                dict(
                    zip(
                        (
                            "contract_id",
                            "filename",
                            "contract_type",
                            "status",
                            "created_at",
                            "latest_task_id",
                            "task_status",
                            "report_id",
                        ),
                        row,
                    )
                )
                for row in visible
            ],
            "next_cursor": (
                encode_cursor(visible[-1][4].isoformat(), visible[-1][0])
                if len(rows) > page_limit
                else None
            ),
            "has_more": len(rows) > page_limit,
        }

    def _get_latest_contract_task(self, contract_id: str) -> ReviewJob | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT j.job_id FROM contract_task_links l JOIN review_jobs j
                        ON j.job_id = l.task_id AND j.tenant_id = l.tenant_id
                    WHERE l.contract_id = %s
                    ORDER BY j.created_at DESC, j.job_id DESC LIMIT 1
                """,
                    (contract_id,),
                )
                row = cur.fetchone()
        return self._get_job(row[0]) if row else None

    def _save_agent_execution(self, record: AgentExecutionRecord) -> None:
        if record.tenant_id != self.tenant_id:
            raise ValueError("execution tenant mismatch")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO agent_executions (execution_id, tenant_id, contract_id, "
                    "task_id, agent_name, input_summary, output_summary, status, "
                    "duration_ms, error, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    tuple(record.model_dump().values()),
                )

    def _list_agent_executions(self, task_id: str) -> list[AgentExecutionRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT execution_id, tenant_id, contract_id, task_id, agent_name, "
                    "input_summary, output_summary, status, duration_ms, error, created_at "
                    "FROM agent_executions WHERE task_id = %s ORDER BY created_at, execution_id",
                    (task_id,),
                )
                rows = cur.fetchall()
        return [
            AgentExecutionRecord.model_validate(
                dict(zip(AgentExecutionRecord.model_fields, row))
            )
            for row in rows
        ]
