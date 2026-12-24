# Security & Safety Review — `integration/api-caller`

- **Safety Level:** `S3`
- **Reviewer:** `@rupeshbharambe24`
- **Status:** Approved for `beta` (re-reviewed after #40)

## Controls Verified
1. Every `POST`, `PUT`, `PATCH` and `DELETE` request asks for approval (`write_request`)
   through `SafetyPolicy.require_approval` before the call is made.
2. A `GET` also asks for approval when it looks state-changing. The path is percent-decoded
   until stable and split on camelCase and every non-alphanumeric character, so `%64elete`,
   `%2564elete`, `delete;jsessionid=…` and `deleteUser` are all caught. Triggers: a path
   token such as `delete`, `remove`, `purge`, `unsubscribe`, `cancel`, `reset`, `revoke` or
   `admin`; a `confirm=`/`force=` parameter; an `action=`/`op=` value containing one of those
   verbs; a method override (`_method=DELETE`); or a GraphQL `mutation` sent as `query=`.
   Free-text query values (a search for "how to delete my account") are not treated as actions.
3. URLs are validated before anything runs:
   - `https` everywhere; `http` only for `localhost`, `*.localhost` and loopback IPs.
   - Refused outright: link-local and cloud-metadata destinations (`169.254.169.254`,
     `[::ffff:169.254.169.254]`, `metadata.google.internal`), multicast, reserved and
     unspecified (`0.0.0.0`) addresses, ambiguous numeric hosts (`2852039166`, `127.1`,
     `0x7f.0.0.1`), backslashes, whitespace, control characters and userinfo (`user:pass@`).
   - Private-network IP literals (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`)
     need approval even for a `GET`.
4. Unapproved writes, state-changing GETs and private-network requests raise
   `ApprovalRequiredError`, and refused URLs raise `ValueError`, in deterministic eval tests
   (`api-09`, `api-26`–`api-40`, `api-55`, `api-59`–`api-63`, `api-66`–`api-85`).
5. `tools.yaml` declares `afe/http` with `read` and `write` permissions, matching what the
   agent does after approval.

## Known limitations
- **DNS-based SSRF is not stopped here.** The agent checks IP literals and known metadata
  hostnames, but it does not resolve DNS names, so a hostname that resolves (or rebinds) to a
  private or metadata address passes. That check has to happen at connect time in the
  `afe/http` MCP server, against the address actually connected to, including redirects.
- Loopback is allowed over `http` for local development, as issue #40 specifies. Deployments
  that expose this agent to untrusted input should block loopback in `afe/http` as well.
- State-change detection for GETs is keyword-based. An endpoint that mutates state under an
  innocent-looking path (`GET /v1/sync`) is not detected. Callers who know their API should
  pass only allow-listed endpoints, or use a non-GET method for writes.
