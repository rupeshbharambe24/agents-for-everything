"""Provider base classes and request/response structures."""

from __future__ import annotations

import base64
import binascii
import json
import re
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
class ImagePart:
    """An image sent with a request: base64 data (without a `data:` prefix) and its MIME type."""

    data: str
    mime_type: str = "image/png"


_IMAGE_MAGIC = (("iVBORw0KGgo", "image/png"), ("/9j/", "image/jpeg"), ("R0lGOD", "image/gif"), ("UklGR", "image/webp"))
_IMAGE_TYPE = re.compile(r"^image/[\w.+-]+$", re.I)
_DATA_URI = re.compile(r"^data:(image/[\w.+-]+);base64,(.*)$", re.S | re.I)
MAX_IMAGE_BYTES = 20 * 1024 * 1024


def inline_image(source: Any) -> ImagePart | None:
    """An `afe://types/ImageSource` as an inline image, or None if it carries no usable image data.

    Accepts `base64` (with an optional `mime_type`) or a `data:image/...;base64,` URI. Remote and
    file URIs return None: providers never fetch or read images themselves. Data that isn't valid
    base64, is empty, or decodes to more than MAX_IMAGE_BYTES also returns None.
    """
    if not isinstance(source, dict):
        return None
    raw, mime = source.get("base64"), source.get("mime_type")
    if not raw:
        m = _DATA_URI.match(str(source.get("uri") or "").strip())
        if not m:
            return None
        mime, raw = mime or m.group(1), m.group(2)
    data = re.sub(r"\s+", "", str(raw))
    try:
        size = len(base64.b64decode(data, validate=True))
    except (binascii.Error, ValueError):
        return None
    if not 0 < size <= MAX_IMAGE_BYTES:
        return None
    if not _IMAGE_TYPE.match(str(mime or "")):
        mime = next((kind for magic, kind in _IMAGE_MAGIC if data.startswith(magic)), "image/png")
    return ImagePart(data=data, mime_type=str(mime).lower())


@dataclass(slots=True)
class CompletionRequest:
    """Normalized model completion request."""

    system_prompt: str
    user_payload: dict[str, Any]
    output_schema: dict[str, Any] | None = None
    temperature: float = 0.1
    max_tokens: int = 2048
    metadata: dict[str, Any] = field(default_factory=dict)
    images: list[ImagePart] = field(default_factory=list)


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
