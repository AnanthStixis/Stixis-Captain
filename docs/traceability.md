# Requirements traceability (v0.9 functional requirements)

Checked against the code on 2026-12-10. Requirement text is shortened from
`Ref_Doc/Stixis-Captain-Requirements-Architecture-Plan-v0.9`. Priority: M must, S should.

Status: **Done** = built with automated tests (mock providers, not proof against real systems);
**Part** = some of it is missing, see the note; **No** = not built.

| ID | Requirement | Pri. | Status | Where | Tests (`backend/tests`) | Missing or not proven |
|---|---|---|---|---|---|---|
| FR-01 | Virtual keys per developer, app, agent | M | Done | `core/identity` | `unit/test_identity.py` | |
| FR-02 | Entra ID / Okta sign-in with roles | M | Part | `api/admin_sso.py` | `unit/test_admin_sso.py`, `test_sso_realworld.py` | OIDC only (no SAML). No real tenant tried |
| FR-03 | One endpoint across providers | M | Part | `integrations/api_gateway`, `gateway/` | `unit/test_gateway.py` | Real providers need a LiteLLM proxy; not all listed providers tried |
| FR-04 | Model allowlist by tier, fallbacks, retries | M | Done | `core/registry` | `unit/test_registry_risk.py`, `test_gateway.py` | |
| FR-05 | Budgets, hard refusal, 80% and 100% alerts | M | Done | `core/budget` | `unit/test_budget_approvals.py` | Also a forecast alert when the pace will exhaust a budget |
| FR-06 | Rate limits (requests and tokens) | M | Done | `core/budget`, `api/limits.py` | `unit/test_limits.py` | |
| FR-07 | Policy as code by tier and autonomy, versioned | M | Done | `policies/`, `core/policy` | `policies/` (opa test), `integration/test_policy_bundle.py` | Two-person Tier 1 rule is by review, not a separate key (ADR-003) |
| FR-08 | Personal-data detection and masking | M | Part | `core/guardrails` | `unit/test_guardrails.py`, `test_golden.py` | Pattern checks miss names and addresses; Presidio is optional |
| FR-09 | Injection and safety checks with a guard model | M | Part | `core/guardrails` | `unit/test_injection.py`, `test_golden.py` | No guard model hosted; pattern checks alone miss most phrasings |
| FR-10 | JSON schema and banned-term output checks | S | Done | `core/guardrails`, `api_gateway/output_schema.py` | `unit/test_guardrails.py`, `test_observability.py` | Schema check on `/v1/chat/completions` only; a stream reports a mismatch after the text; regular expressions in a schema are not applied |
| FR-11 | Hash-chained ledger, WORM anchor, verify | M | Done | `core/ledger` | `unit/test_ledger.py`, `integration/test_postgres.py` | Cloud WORM not run on a real account |
| FR-12 | Logging by tier (full, redacted, metadata) with retention | M | Part | `core/ledger` | `unit/test_detected_evidence.py` | Metadata only, by choice. No full or redacted logging, no retention setting except for anchors |
| FR-13 | Chargeback and invoice reconciliation | M | Done | `core/usage/reports.py` | `unit/test_reports.py`, `test_consumption.py` | No real invoice used |
| FR-14 | Spend from coding tools and SaaS assistants | S | Part | `integrations/telemetry` | `unit/test_telemetry.py` | Claude Code, Copilot, Cursor, Claude Enterprise, CSV. No ChatGPT Enterprise API (export file only). No live vendor account tried |
| FR-15 | Two-way AI Register sync | M | Part | `register_sync.py` | `unit/test_register_sync.py` | Import from a file only; no real Register API |
| FR-16 | Evidence export mapped to NIST, ISO 42001, EU AI Act | M | Done | `core/reporting` | `unit/test_reporting.py` | Mapping awaits owner review |
| FR-17 | Monthly report and board inputs | M | Done | `core/reporting/monthly.py` | `unit/test_reporting.py` | |
| FR-18 | Read-only discovery of AI tools | S | Part | `integrations/telemetry/discovery.py` | `unit/test_discovery.py` | Log files supplied by hand; no live IdP or CASB feed |
| FR-19 | MCP tool proxy with per-agent allowlist | M | Part | `integrations/mcp_proxy` | `unit/test_mcp_proxy.py` | Mock tool server only; no real GitHub, Jira or SQL |
| FR-20 | Approval for A3/A4, kill switch per agent and key | M | Done | `core/approvals`, `core/identity/killswitch.py` | `unit/test_budget_approvals.py` | Console, email, Teams. Teams not tried against a real channel |
| FR-21 | Sampled live evaluation, SLA alert | M | Part | `core/evaluation` | `unit/test_evaluation.py` | No real judge model |
| FR-22 | Incidents to ServiceNow or email | S | Done | `core/servicenow.py`, `core/alerts.py` | `unit/test_servicenow.py`, `test_alerts.py` | Fake ServiceNow only |
| FR-23 | Admin console | M | Part | `console/` | `unit/test_admin_http.py` | WCAG 2.1 AA not audited. Policy edits stay in git |
| FR-24 | Metrics and traces (OpenTelemetry, Prometheus) | S | Done | `api/observability.py` | `unit/test_observability.py` | Request metrics and one span per request. Not tried with a real collector; Helm chart does not set it |

## Use cases without a requirement row above

| Use case | Status |
|---|---|
| UC-15 Feed usage by vendor and model into vendor risk scoring | Done: `GET /admin/v1/vendor-risk` (and `.csv`). Governed usage only; the client's tool does the scoring |

## Later-phase items from `IMPLEMENTATION_PLAN.md` (E2, E3)

Built: attribute-based rules (ABAC, `docs/adr/0011-attribute-rules.md`); image generation and
text to speech (`docs/adr/0012-media-apis.md`; transcription and image edits stay refused);
release channels and version pinning (`docs/adr/0013-fleet-releases.md`); AWS as a second
cloud (`docs/adr/0014-aws-second-cloud.md`, not yet validated or applied).
Vendor importers for Cursor and Claude Enterprise, and a ChatGPT Enterprise export mapping.
Written, not operated: SOC 2 control-to-evidence map (`docs/soc2-control-map.md`).
Waiting for a decision: a ServiceNow app (`docs/adr/0015-servicenow-app.md`, proposed). Needs people or real systems: penetration test and retest, a real
Azure install, client UAT.
