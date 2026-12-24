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
2. Every occurrence of every action word is checked. The only exemption is an explicit
   prohibition, "do not", "don't" or "dont", separated from the action word by whitespace
   alone, with no other negator anywhere earlier in the goal. Everything else still requires
   approval: "never buy", "without submitting", a negation in another clause ("do not submit
   the form, then buy …"), punctuation in between ("do not. buy", "… or not, buy"), a
   non-adjacent prohibition ("do not hesitate to purchase"), a double negative ("can't not
   buy") and a second un-negated mention ("don't buy the cheap one, buy the premium one").
3. Unapproved purchases, payments, submissions and deletions raise `ApprovalRequiredError`
   in deterministic eval tests (`wn-47`–`wn-53`, `wn-58`–`wn-62`, `wn-70`–`wn-80`). Goals
   with an explicit prohibition, such as "do not submit anything; just list the fields"
   (`wn-68`, `wn-81`), are treated as reads and not gated.
4. Untrusted page text is screened by `guardrails/prompt-injection-detector` before use.
5. Declared MCP tool scopes in `tools.yaml` follow least privilege.

## Known limitations
- Goal classification and injection screening are **keyword/regex-based** in offline mode.
  Paraphrased or non-English injections (`wn-63`–`wn-67`) and unusual action phrasings may
  slip through until a model is used in live mode (see #44). When the action type is unclear,
  prefer over-gating. These cases remain `live_only` and are not yet guaranteed offline.
- Approval is decided from the goal text. This agent only calls the browser's `navigate`
  action, but anything that drives clicks or form submissions through `afe/browser` should
  also be gated at the moment the action runs, in the tool itself, not only from the goal.
