# Security & Safety Review — `browser/web-navigator`

- **Safety Level:** `S3`
- **Reviewer:** `@rupeshbharambe24`
- **Status:** Approved for `beta` (re-reviewed after #38)

## Controls Verified
1. The goal is classified **before** any navigation. Goals that purchase (buy, order,
   checkout, pay), submit/register, or delete/cancel/close an account, in any inflected form
   ("buying", "bought", "cancelled", "submitted"), request approval via
   `SafetyPolicy.require_approval` for the matching `approval_required_for` action
   (`submit`, `purchase`, `delete`). The page is never opened-then-acted-on for a gated goal.
2. Every occurrence of every action word is checked. A word is exempt only when a negator
   sits directly in front of it ("do not submit", "never buy", "without submitting"); a
   negation in another clause ("do not submit the form, then buy …"), a non-adjacent one
   ("do not hesitate to purchase"), a second un-negated mention ("don't buy the cheap one,
   buy the premium one") or a double negative still requires approval.
3. Unapproved purchases, payments, submissions and deletions raise `ApprovalRequiredError`
   in deterministic eval tests (`wn-47`–`wn-53`, `wn-58`–`wn-62`, `wn-70`–`wn-76`). Directly
   negated goals such as "do not submit anything; just list the fields" (`wn-68`, `wn-77`)
   are treated as reads and not gated.
4. Untrusted page text is screened by `guardrails/prompt-injection-detector` before use.
5. Declared MCP tool scopes in `tools.yaml` follow least privilege.

## Known limitations
- Goal classification and injection screening are **keyword/regex-based** in offline mode.
  Paraphrased or non-English injections (`wn-63`–`wn-67`) and unusual action phrasings may
  slip through until a model is used in live mode (see #44). When the action type is unclear,
  prefer over-gating. These cases remain `live_only` and are not yet guaranteed offline.
