"""Provider base classes and request/response structures."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class ProviderConfig:
    """Configuration for a model provider."""

    name: str
    model: str
    api_key: str | None = None
    base_url: str | None = None
    timeout_seconds: float = 30.0


@dataclass(slots=True)
class CompletionRequest:
    """Normalized model completion request."""

    system_prompt: str
    user_payload: dict[str, Any]
    output_schema: dict[str, Any] | None = None
    temperature: float = 0.1
    max_tokens: int = 2048
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CompletionResponse:
    """Normalized model completion response."""

    content: str
    parsed_json: dict[str, Any] | None = None
    model: str = "unknown"
    provider: str = "unknown"
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


def user_message(request: CompletionRequest) -> str:
    """The user turn sent to a model: the JSON payload, then the output schema when one is set.

    Models only produce the right shape reliably when they can see it, so every
    provider that doesn't enforce the schema natively includes it here.
    """
    msg = json.dumps(request.user_payload, ensure_ascii=False)
    if request.output_schema is not None:
        msg += (
            "\n\nReturn only a JSON object that matches this JSON Schema:\n"
            + json.dumps(request.output_schema, ensure_ascii=False)
        )
    return msg


class BaseModelProvider(ABC):
    """Abstract base class implemented by all model providers."""

    def __init__(self, config: ProviderConfig) -> None:
        self.config = config

    @abstractmethod
    def complete(self, request: CompletionRequest) -> CompletionResponse:
        """Execute a completion request and return structured/text output."""
