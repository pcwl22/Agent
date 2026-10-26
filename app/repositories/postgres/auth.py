"""Login rate limiting and server-side session revocation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


class AuthMixin:
    """Login rate limiting and server-side session revocation."""

    def _login_rate_limit_retry_after(
        self,
        key: str,
        *,
        window_seconds: int,
    ) -> int | None:
        """Read a process-independent pre-authentication failure budget."""
        now = datetime.now(timezone.utc)
        window = timedelta(seconds=max(1, int(window_seconds)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT blocked_until, window_started_at "
                    "FROM login_rate_limits WHERE limiter_key = %s",
                    (key,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                blocked_until, window_started_at = row
                if blocked_until is not None and blocked_until > now:
                    return max(1, int((blocked_until - now).total_seconds() + 0.999))
                if window_started_at <= now - window:
                    cur.execute(
                        "DELETE FROM login_rate_limits WHERE limiter_key = %s",
                        (key,),
                    )
                return None

    def _login_rate_limit_record_failure(
        self,
        key: str,
        *,
        max_failures: int,
        window_seconds: int,
        block_seconds: int,
    ) -> None:
        """Atomically increment a shared login failure budget."""
        now = datetime.now(timezone.utc)
        window = timedelta(seconds=max(1, int(window_seconds)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO login_rate_limits (limiter_key, failure_count) "
                    "VALUES (%s, 0) ON CONFLICT (limiter_key) DO NOTHING",
                    (key,),
                )
                cur.execute(
                    "SELECT failure_count, window_started_at, blocked_until "
                    "FROM login_rate_limits WHERE limiter_key = %s FOR UPDATE",
                    (key,),
                )
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError("login rate limit row was not created")
                failure_count, window_started_at, blocked_until = row
                if window_started_at <= now - window:
                    failure_count = 0
                    window_started_at = now
                failure_count = int(failure_count) + 1
                if failure_count >= max(1, int(max_failures)):
                    blocked_until = now + timedelta(seconds=max(1, int(block_seconds)))
                cur.execute(
                    """
                    UPDATE login_rate_limits
                    SET failure_count = %s,
                        window_started_at = %s,
                        blocked_until = %s,
                        last_seen_at = %s
                    WHERE limiter_key = %s
                    """,
                    (failure_count, window_started_at, blocked_until, now, key),
                )
                retention = max(3600, int(window_seconds) + int(block_seconds)) * 2
                cur.execute(
                    "DELETE FROM login_rate_limits "
                    "WHERE limiter_key <> %s "
                    "AND last_seen_at < now() - make_interval(secs => %s)",
                    (key, retention),
                )

    def _login_rate_limit_record_success(self, key: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM login_rate_limits WHERE limiter_key = %s",
                    (key,),
                )

    def _create_auth_session(
        self, session_id: str, username: str, expires_at: int
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO auth_sessions (session_id, username, expires_at) "
                    "VALUES (%s, %s, to_timestamp(%s))",
                    (session_id, username, expires_at),
                )

    def _revoke_auth_session(self, session_id: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE auth_sessions SET revoked_at = now() WHERE session_id = %s",
                    (session_id,),
                )

    def _is_auth_session_active(self, session_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM auth_sessions "
                    "WHERE session_id = %s AND revoked_at IS NULL AND expires_at > now()",
                    (session_id,),
                )
                return cur.fetchone() is not None
