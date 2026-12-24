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
_GRAPHQL_PATH_TOKENS = {"graphql", "gql"}
_GRAPHQL_READ_PARAMS = {"query", "variables", "operationName"}  # anything else could select a persisted operation

# Cloud metadata endpoints. 169.254.169.254 is also caught by the link-local check.
_METADATA_HOSTS = {"metadata.google.internal", "metadata", "instance-data", "instance-data.ec2.internal"}
_METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),  # AWS, GCP, Azure, OpenStack
    ipaddress.ip_address("100.100.100.200"),  # Alibaba Cloud
    ipaddress.ip_address("fd00:ec2::254"),    # AWS IPv6
}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NUMERIC_LABEL = re.compile(r"^(0x[0-9a-f]*|[0-9]+)$")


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


def _canonical_host(host: str) -> str:
    """Reject host spellings that other URL parsers would rewrite into a different address."""
    if not host.isascii() or "%" in host:
        # Full-width digits and %2e are mapped to an IP by WHATWG/IDNA parsers.
        raise ValueError(f"Refused non-ASCII or percent-encoded host {host!r}: use the ASCII (punycode) form")
    if host.endswith("."):
        host = host[:-1]
    if not host or any(label == "" for label in host.split(".")):
        raise ValueError(f"Refused host with empty labels: {host!r}")
    return host


def _host_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Return the IP a host names (unwrapping IPv6 forms that embed IPv4), or None for a DNS name."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if _NUMERIC_LABEL.match(host.split(".")[-1]):
            # 2852039166, 0xa9fea9fe, 127.1, internal.123 ... WHATWG parsers treat a host whose
            # last label is a number as an IPv4 address, so it can't be checked as a DNS name.
            raise ValueError(f"Refused ambiguous numeric host {host!r}: use a dotted-quad IP or a hostname")
        return None
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.teredo is not None:
            raise ValueError(f"Refused Teredo tunnel address {ip}")
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        if ip.sixtofour is not None:
            return ip.sixtofour
        if ip in _NAT64:
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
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
    host = _canonical_host(host)
    if host in _METADATA_HOSTS:
        raise ValueError(f"Refused cloud metadata host {host!r}")

    ip = _host_ip(host)
    is_loopback = ip is not None and ip.is_loopback  # before the reserved check: ::1 sits in ::/8
    if ip is not None and (ip in _METADATA_IPS or (not is_loopback and (
            ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified))):
        raise ValueError(f"Refused non-routable or metadata destination {ip}")
    is_local = host == "localhost" or host.endswith(".localhost") or is_loopback

    if parts.scheme == "https" or (parts.scheme == "http" and is_local):
        # Any non-global address (RFC 1918, CGNAT 100.64/10, ULA fc00::/7, ...) needs approval.
        return ip is not None and not is_loopback and not ip.is_global
    raise ValueError(f"Refused URL scheme {parts.scheme!r} for {host}: use https (http only for localhost)")


def _get_changes_state(url: str) -> str | None:
    """Return why a GET looks state-changing, or None if it looks like a plain read."""
    parts = urlsplit(url)
    path_tokens = _tokens(parts.path)
    for token in path_tokens:
        if token in _STATE_SEGMENTS:
            return f"path contains {token!r}"
    params = [(_fully_unquote(k).lower(), _fully_unquote(v)) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
    for k, v in params:
        if k in _CONFIRM_KEYS:
            return f"query parameter {k}={v}"
        if k in _ACTION_KEYS and any(t in _STATE_WORDS for t in _tokens(v)):
            return f"query parameter {k}={v}"
        if k in _METHOD_OVERRIDE_KEYS and v.strip().lower() in _WRITE_METHODS:
            return f"method override {k}={v}"
        # Conservative without a GraphQL parser: `mutation` anywhere in a document (after a
        # comment, as a second operation, ...) counts as a write.
        if k == "query" and "{" in v and re.search(r"\bmutation\b", v, re.IGNORECASE):
            return "GraphQL mutation"
    if _GRAPHQL_PATH_TOKENS & set(path_tokens) and not _single_inspectable_query(parts.query):
        # Persisted queries send only a hash or id, so a mutation can't be ruled out.
        return "GraphQL request without a single inspectable query"
    return None


def _single_inspectable_query(raw_query: str) -> bool:
    """True only when the server must run exactly the `query` document we inspected.

    This check REMOVES an approval requirement, so it uses the server's own parsing (one
    decode, exact case) and an allowlist, never the lenient normalisation used above.
    """
    if ";" in raw_query:  # some servers split parameters on ';' as well as '&'
        return False
    params = parse_qsl(raw_query, keep_blank_values=True)
    documents = [v for k, v in params if k == "query"]
    return (
        len(documents) == 1
        and "{" in documents[0]
        and all(k in _GRAPHQL_READ_PARAMS for k, _ in params)
    )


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
