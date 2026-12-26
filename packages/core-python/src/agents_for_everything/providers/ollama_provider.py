"""Local-first Ollama provider (`/api/chat`)."""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from ._http import ProviderHTTPError, extract_json_object, post_json
from .base import BaseModelProvider, CompletionRequest, CompletionResponse, ProviderConfig, user_message


def ollama_base_url(raw: str | None) -> str:
    """A URL for the Ollama API from an OLLAMA_HOST-style value.

    OLLAMA_HOST is also the daemon's bind address, so it is often `0.0.0.0` or
    `host:port` without a scheme. Like the Ollama CLI: no scheme means http on
    port 11434, an explicit scheme keeps its own default port, and a wildcard
    bind address is reached through loopback.
    """
    value = (raw or "").strip().rstrip("/") or "http://localhost:11434"
    bare = "://" not in value
    parts = urlsplit(f"http://{value}" if bare else value)
    host = parts.hostname or "localhost"
    if host in {"0.0.0.0", "::"}:
        host = "127.0.0.1"
    netloc = f"[{host}]" if ":" in host else host
    port = parts.port or (11434 if bare else None)
    if port:
        netloc = f"{netloc}:{port}"
    return f"{parts.scheme}://{netloc}{parts.path.rstrip('/')}"


class OllamaProvider(BaseModelProvider):
    """Calls a local or on-prem Ollama daemon."""

    def __init__(self, config: ProviderConfig | None = None) -> None:
        cfg = config or ProviderConfig(
            name="ollama",
            model=os.environ.get("AFE_MODEL", "llama3.2"),
            base_url=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
            timeout_seconds=120.0,
        )
        super().__init__(cfg)

    def complete(self, request: CompletionRequest) -> CompletionResponse:
        base = ollama_base_url(self.config.base_url)
        user: dict[str, object] = {"role": "user", "content": user_message(request)}
        if request.images:
            user["images"] = [img.data for img in request.images]
        payload: dict[str, object] = {
            "model": self.config.model,
            "stream": False,
            "options": self._options(request),
            "messages": [{"role": "system", "content": request.system_prompt}, user],
        }
        if request.output_schema is not None:
            # Structured outputs (Ollama >= 0.5) constrain decoding to the schema.
            payload["format"] = request.output_schema
        try:
            data = self._post(base, payload)
        except ProviderHTTPError as exc:
            # Older daemons, or schemas the grammar converter can't handle, are
            # rejected with an HTTP error: retry once in plain JSON mode.
            if request.output_schema is None or not str(exc).startswith("HTTP "):
                raise
            data = self._post(base, {**payload, "format": "json"})
        text = data.get("message", {}).get("content", "")
        return CompletionResponse(
            content=text,
            parsed_json=extract_json_object(text),
            model=self.config.model,
            provider="ollama",
            input_tokens=int(data.get("prompt_eval_count", 0)),
            output_tokens=int(data.get("eval_count", 0)),
        )

    @staticmethod
    def _options(request: CompletionRequest) -> dict[str, object]:
        options: dict[str, object] = {"temperature": request.temperature}
        # The daemon's default context window can be far larger than an agent needs, and its
        # KV cache then pushes model layers off a small GPU. AFE_OLLAMA_NUM_CTX caps it.
        raw = os.environ.get("AFE_OLLAMA_NUM_CTX", "").strip()
        if raw.isdigit() and int(raw) > 0:
            options["num_ctx"] = int(raw)
        return options

    def _post(self, base: str, payload: dict[str, object]) -> dict:
        return post_json(f"{base}/api/chat", payload, {}, timeout_seconds=self.config.timeout_seconds)
