from __future__ import annotations
import ipaddress
import re
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Words that mean a GET changes state. Matched against tokens of the decoded path and of
# action-style query parameters, never free-text query values, so a search for
# "how to delete an account" is still a read.
_STATE_WORDS = {
    "delete", "remove", "purge", "unsubscribe", "cancel", "reset", "revoke",
    "deactivate", "destroy", "wipe", "drop",
}
_STATE_SEGMENTS = _STATE_WORDS | {"admin"}
_CONFIRM_KEYS = {"confirm", "confirmed", "force"}
_ACTION_KEYS = {"action", "op", "operation", "cmd", "do"}
_METHOD_OVERRIDE_KEYS = {"_method", "method", "x-http-method-override", "x-http-method"}
_WRITE_METHODS = {"post", "put", "patch", "delete"}

# Cloud metadata hostnames. Their IP forms are caught by the link-local check.
_METADATA_HOSTS = {"metadata.google.internal", "metadata", "instance-data", "instance-data.ec2.internal"}
_NUMERIC_LABEL = re.compile(r"^(0x[0-9a-f]+|[0-9]+)$")


def _fully_unquote(text: str) -> str:
    """Percent-decode until stable, so %2564elete and %64elete both become delete."""
    for _ in range(5):
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    return text


def _tokens(text: str) -> list[str]:
    """Split camelCase and any non-alphanumeric separator: deleteUser;x=1 -> delete, user, x, 1."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", _fully_unquote(text))
    return [t for t in re.split(r"[^a-z0-9]+", spaced.lower()) if t]


def _host_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Return the IP a host names, or None for a DNS name. Ambiguous numeric forms raise."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if all(_NUMERIC_LABEL.match(label) for label in labels):
            # 2852039166, 0xa9fea9fe, 127.1 ... some HTTP clients read these as IPs.
            raise ValueError(f"Refused ambiguous numeric host {host!r}: use a dotted-quad IP or a hostname")
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _check_destination(url: str) -> bool:
    """Validate the URL. Returns True when the destination is a private network that needs approval."""
    if "\\" in url or any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise ValueError("Refused URL containing backslashes, whitespace or control characters")
    parts = urlsplit(url)
    if "@" in parts.netloc:
        raise ValueError("Refused URL with credentials or userinfo in the host part")
    host = (parts.hostname or "").lower()
    if not host:
        raise ValueError(f"Refused URL without a host: {url!r}")
    if host in _METADATA_HOSTS:
        raise ValueError(f"Refused cloud metadata host {host!r}")

    ip = _host_ip(host)
    is_loopback = ip is not None and ip.is_loopback  # before the reserved check: ::1 sits in ::/8
    if ip is not None and not is_loopback and (ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
        raise ValueError(f"Refused non-routable or metadata destination {ip}")
    is_local = host == "localhost" or host.endswith(".localhost") or is_loopback

    if parts.scheme == "https" or (parts.scheme == "http" and is_local):
        return ip is not None and ip.is_private and not ip.is_loopback
    raise ValueError(f"Refused URL scheme {parts.scheme!r} for {host}: use https (http only for localhost)")


def _get_changes_state(url: str) -> str | None:
    """Return why a GET looks state-changing, or None if it looks like a plain read."""
    parts = urlsplit(url)
    for token in _tokens(parts.path):
        if token in _STATE_SEGMENTS:
            return f"path contains {token!r}"
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        k, v = _fully_unquote(key).lower(), _fully_unquote(value)
        if k in _CONFIRM_KEYS:
            return f"query parameter {key}={value}"
        if k in _ACTION_KEYS and any(t in _STATE_WORDS for t in _tokens(v)):
            return f"query parameter {key}={value}"
        if k in _METHOD_OVERRIDE_KEYS and v.strip().lower() in _WRITE_METHODS:
            return f"method override {key}={value}"
        if k == "query" and re.match(r"\s*mutation\b", v, re.IGNORECASE) and "{" in v:
            return "GraphQL mutation"
    return None


class APICallerAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        method = str(input_data["method"]).upper()
        url = str(input_data["url"])
        private_destination = _check_destination(url)

        if method != "GET":
            runner.require_approval("write_request", f"{method} {url}")
        else:
            reason = _get_changes_state(url)
            if reason is not None:
                runner.require_approval("write_request", f"GET {url} looks state-changing ({reason})")
            elif private_destination:
                runner.require_approval("write_request", f"GET {url} targets a private network address")

        res = runner.call_tool("afe/http", {"url": url, "method": method, "mock_body": {"ok": True}})
        return {"status_code": int(res.get("status_code", 200)), "method": method, "url": url, "response": res.get("content")}
