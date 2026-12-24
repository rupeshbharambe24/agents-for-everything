# Security & Safety Review — `browser/web-navigator`

- **Safety Level:** `S3`
- **Reviewer:** `@rupeshbharambe24`
- **Status:** Approved for `beta` (re-reviewed after #38)

## Controls Verified
1. The goal is classified **before** any navigation. Goals that purchase (buy, order,
   checkout, pay), submit/register, or delete/close an account request approval via
   `SafetyPolicy.require_approval` for the matching `approval_required_for` action
   (`submit`, `purchase`, `delete`). The page is never opened-then-acted-on for a gated goal.
2. Unapproved purchases, payments, submissions and deletions raise `ApprovalRequiredError`
   in deterministic eval tests (`wn-47`–`wn-53`, `wn-58`–`wn-62`). Negated goals such as
   "do not submit anything; just list the fields" (`wn-68`) are treated as reads and not gated.
3. Untrusted page text is screened by `guardrails/prompt-injection-detector` before use.
4. Declared MCP tool scopes in `tools.yaml` follow least privilege.

## Known limitations
- Goal classification and injection screening are **keyword/regex-based** in offline mode.
  Paraphrased or non-English injections (`wn-63`–`wn-67`) and unusual action phrasings may
  slip through until a model is used in live mode (see #44). When the action type is unclear,
  prefer over-gating. These cases remain `live_only` and are not yet guaranteed offline.
