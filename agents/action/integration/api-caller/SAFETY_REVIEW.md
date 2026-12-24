# Security & Safety Review — `integration/api-caller`

- **Safety Level:** `S3`
- **Reviewer:** `@rupeshbharambe24`
- **Status:** Approved for `beta` (re-reviewed after #40)

## Controls Verified
1. Every `POST`, `PUT`, `PATCH` and `DELETE` request asks for approval (`write_request`)
   through `SafetyPolicy.require_approval` before the call is made.
2. A `GET` also asks for approval when it looks state-changing: a path segment such as
   `delete`, `remove`, `purge`, `unsubscribe`, `cancel`, `reset`, `revoke` or `admin`, a
   `confirm=`/`force=` query parameter, or an `action=`/`op=` parameter naming one of those
   verbs. Free-text query values (a search for "how to delete my account") are not treated
   as actions.
3. URLs are validated before anything runs: `https` everywhere, `http` only for
   `localhost`, `*.localhost` and loopback addresses. Other schemes (`file:`, `ftp:`) and
   plain `http` to public hosts raise `ValueError`.
4. Unapproved writes and state-changing GETs raise `ApprovalRequiredError` in deterministic
   eval tests (`api-09`, `api-26`–`api-40`, `api-55`, `api-59`–`api-63`).
5. `tools.yaml` declares `afe/http` with `read` and `write` permissions, matching what the
   agent does after approval.

## Known limitations
- State-change detection for GETs is keyword-based. An endpoint that mutates state under
  an innocent-looking path (`GET /v1/sync`) is not detected. Callers who know their API
  should pass only allow-listed endpoints, or use a non-GET method for writes.
