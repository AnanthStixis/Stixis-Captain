# ADR-015: Whether to build a ServiceNow app

- Status: **Proposed.** Not decided. Nothing in this record is built.
- Source: `IMPLEMENTATION_PLAN.md` §7, E3 ("ServiceNow app decision at M4").

## Context
Captain already opens ServiceNow incidents for alerts (`core/servicenow.py`, FR-22): it calls the Table API as an integration user, for CRITICAL alerts by default, with no prompts, answers or secrets, and retries if ServiceNow is down. It has been tested only against a fake ServiceNow. Nothing flows back: closing an incident changes nothing in Captain.

A "ServiceNow app" would be software installed **inside** a client's ServiceNow. The question is whether clients need that.

## Options

| Option | What it is | Gives | Costs |
|---|---|---|---|
| **A. Keep the connector** (recommended for now) | Today's incidents; verify it against a real instance and document the field mapping | Alerts in the client's queue | Small. No two-way flow |
| **B. Connector plus setup pack** | A, plus a short guide and importable configuration for the integration user, assignment rules and de-duplication on `correlation_id` | Faster set-up per client | A few days; to be maintained per ServiceNow release |
| **C. Scoped app** | An app in ServiceNow: approve held tool calls there, show Captain's AI register and sync it, dashboards | Approvals and the register where some clients already work | Weeks, plus a developer instance, ServiceNow skills, publishing and certification if listed in their store (requirements and fees not checked), and support of two products |

## Recommendation
**A now.** Do B when a first client asks for incidents. Consider C only if a client commits to using ServiceNow for approvals or as their AI register, and after checking store requirements.

## What would change the answer
- A client contract that requires approvals inside ServiceNow.
- The client's AI register (FR-15) living in ServiceNow: a register sync over its API may then be enough, without an app.

## Decision needed from you
Choose A, B or C, and say whether a ServiceNow developer instance is available for verification.
