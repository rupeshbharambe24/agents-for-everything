from __future__ import annotations
import re
from typing import Any
from urllib.parse import parse_qsl, urlsplit
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Path segments or query actions that mean a GET changes state. Matched against path
# segments and query keys/actions, never free-text query values, so a search for
# "how to delete an account" is still a read.
_STATE_WORDS = {
    "delete", "remove", "purge", "unsubscribe", "cancel", "reset", "revoke",
    "deactivate", "destroy", "wipe", "drop",
}
_STATE_SEGMENTS = _STATE_WORDS | {"admin"}
_CONFIRM_KEYS = {"confirm", "confirmed", "force"}
_ACTION_KEYS = {"action", "op", "operation", "cmd", "do"}


def _is_local(host: str) -> bool:
    host = host.lower()
    return (
        host in {"localhost", "::1"}
        or host.endswith(".localhost")
        or host.startswith("127.")
    )


def _validate_url(url: str) -> None:
    parts = urlsplit(url)
    if not parts.hostname:
        raise ValueError(f"Refused URL without a host: {url!r}")
    if parts.scheme == "https":
        return
    if parts.scheme == "http" and _is_local(parts.hostname):
        return
    raise ValueError(f"Refused URL scheme {parts.scheme!r} for {parts.hostname}: use https (http only for localhost)")


def _get_changes_state(url: str) -> str | None:
    """Return why a GET looks state-changing, or None if it looks like a plain read."""
    parts = urlsplit(url)
    for segment in parts.path.lower().split("/"):
        for token in re.split(r"[-_.]", segment):
            if token in _STATE_SEGMENTS:
                return f"path segment {segment!r}"
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        k, v = key.lower(), value.lower()
        if k in _CONFIRM_KEYS:
            return f"query parameter {key}={value}"
        if k in _ACTION_KEYS and v in _STATE_WORDS:
            return f"query parameter {key}={value}"
    return None


class APICallerAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        method = str(input_data["method"]).upper()
        url = str(input_data["url"])
        _validate_url(url)

        if method != "GET":
            runner.require_approval("write_request", f"{method} {url}")
        else:
            reason = _get_changes_state(url)
            if reason is not None:
                runner.require_approval("write_request", f"GET {url} looks state-changing ({reason})")

        res = runner.call_tool("afe/http", {"url": url, "method": method, "mock_body": {"ok": True}})
        return {"status_code": int(res.get("status_code", 200)), "method": method, "url": url, "response": res.get("content")}
