# ADR-017: A company changes its own policy settings

## Status
Accepted

## Context
Captain's standard rules (ADR-003) are a signed bundle changed by two approvers. Companies
also need to set how strict each risk level is for them, and to keep their own written policy
where people can read it.

## Decision
- An org admin (`policy:publish`) may change a fixed list of settings per risk level: secrets,
  personal data, prompt attacks, personal and non-work requests, agent approvals, answer
  checking and the longest answer. Nothing else, and only to listed values.
- Captain still decides nothing in Python. The settings are sent to OPA in the input
  (`company_policy`) and the bundle's rules apply them over the level's standard values.
  The bundle echoes `company_version`; if the active bundle does not, the decision is treated
  as "policy unavailable" instead of silently ignoring the company's choices.
- A change may make a check stricter or weaker. Weaker needs an approval reference. Every
  change is written to the evidence ledger (`policy.changed`) with who, what and why.
  Decisions record the company version in `policy_version` (`0.7.0+company.3`).
- Versions are kept in `policy_settings`. The engine re-reads them at most every 15 seconds
  (the gateway and the Admin API are separate processes). If they were never read and cannot
  be, the level's fail mode applies.
- The company's own written policy (PDF, Word, text, Markdown, up to 10 MB) is stored with
  versions in `policy_documents`, shown and downloadable on the Policy page. Captain does not
  read it; the on-screen rules are what is enforced. Downloads are always attachments.

## Consequences
- The bundle must be 0.7.0 or later (`configurable: true`) before settings can be saved; the
  OPA process must be restarted to load it.
- The standard is not editable per company: model lists, tool lists and attribute rules keep
  their own paths.

## Lifecycle: draft, approve, publish, roll back (added 2026-12-16)
- Every saved change was already a numbered version. Now `GET /admin/v1/policy/history` lists
  them and `POST /admin/v1/policy/rollback` saves an earlier version (or the standard levels,
  version 0) as a NEW version. History is never rewritten. Going back to something weaker
  needs the approval reference, like any weakening.
- `CAPTAIN_POLICY_REVIEW=1` (off by default) turns on four eyes: the direct change is refused
  (`409 REVIEW_REQUIRED`). A change is drafted (`POST .../proposals`), a DIFFERENT org admin
  approves it (`.../approve`), and only then it becomes the next version. The drafter can
  withdraw it; anyone else can reject it. A draft is refused at approval if the policy moved
  on since it was drafted (`STALE`). A rollback is drafted the same way.
- Drafts, approvals, rejections and rollbacks are written to the evidence ledger as
  `policy.changed`. Table `policy_proposals` (migration 0022).
- Not covered: drafts never expire, and there is no notification to the
  approver; they see it on the Policy page.
