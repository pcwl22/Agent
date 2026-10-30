"""Versioned prompts loaded from reviewed YAML files."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate, PromptTemplate


_PROMPT_DIR = Path(__file__).parent / "prompts"
_PROMPT_ID = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class PromptSpec:
    id: str
    version: str
    system: str
    user: str
    retry: str

    def render(self, variables: dict[str, Any]) -> list[BaseMessage]:
        # The system prompt contains literal JSON braces, so keep it a concrete
        # message rather than letting the template engine interpret them.
        template = ChatPromptTemplate.from_messages(
            [SystemMessage(content=self.system), ("human", self.user)]
        )
        return template.format_messages(**variables)

    def render_retry(self, error: str) -> str:
        return PromptTemplate.from_template(self.retry).format(error=error)


@lru_cache(maxsize=32)
def load_prompt(prompt_id: str) -> PromptSpec:
    if not _PROMPT_ID.fullmatch(prompt_id):
        raise ValueError("invalid prompt id")
    path = _PROMPT_DIR / f"{prompt_id}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("id") != prompt_id:
        raise ValueError(f"invalid prompt: {prompt_id}")
    values = {key: data.get(key) for key in ("id", "version", "system", "user", "retry")}
    if not all(isinstance(value, str) and value for value in values.values()):
        raise ValueError(f"incomplete prompt: {prompt_id}")
    return PromptSpec(
        id=str(values["id"]), version=str(values["version"]),
        system=str(values["system"]), user=str(values["user"]),
        retry=str(values["retry"]),
    )
