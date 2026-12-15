# ADR 0016: Keep the text of requests, masked, for a short time

Status: accepted (2026-12)

## Context
Org admins could see that Captain refused a request and why in general, but not what was
sent, so they could not tell a correct refusal from a wrong one. Until now Captain stored
no request text at all.

## Decision
Keep what a request sent, and nothing else (amended 2026-12: first refusals only, then
every AI call at the org's request, so a decision can be checked whatever it was):

- every request, allowed or refused. Allowed calls are masked in the background so the
  answer is not slowed; if the queue is full the text is skipped, never the call;
- only the person's latest message, or a tool call's name and arguments, up to 8,000 characters;
- passwords, secrets and personal data the detectors find are masked before storing;
- encrypted with the master key that protects AI provider keys (`CAPTAIN_SECRETS_KEY`).
  No key, or masking fails: nothing is kept;
- deleted after 30 days (`CAPTAIN_REJECTED_INPUT_DAYS`, `0` turns it off), and when the
  person is erased (ADR-005);
- readable by org admins only (not by other roles that hold `content:read`), from Activity.
  Each read is written to the evidence ledger (`input.viewed`).

AI answers are never stored. The evidence ledger is unchanged
and holds no text.

## Consequences
- This is now one row per AI call for 30 days: more personal text held, and more storage.
- Captain now holds some personal and confidential text for up to 30 days. Masking depends
  on the detectors and cannot promise to catch every detail; privacy notices should say so.
- Table `rejected_requests` (migration 0017). Database backups keep the encrypted rows for
  as long as the backups live.
