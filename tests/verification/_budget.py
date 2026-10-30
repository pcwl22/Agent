"""Shared wide stage budget for tests that audit recorded request deadlines."""

from verification.adjudication import AdjudicationConfig
from verification.agent import AgentConfig


def wide_settings() -> AdjudicationConfig:
    """The audit asserts accounting consistency, not wall-clock speed; give each
    stage a wide budget so a loaded CI runner cannot trip the deadline check."""
    return AdjudicationConfig(
        initial=AgentConfig(max_seconds=3600),
        assessment=AgentConfig(max_steps=4, max_model_calls=6, max_seconds=3600),
        adjudication=AgentConfig(
            max_steps=1, max_model_calls=2, max_reserved_tokens=200000, max_seconds=3600
        ),
    )
