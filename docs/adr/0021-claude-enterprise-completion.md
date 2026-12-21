# 0021. Claude Enterprise: Compliance importer and account type

Status: accepted

## Context
Enterprise support already had the inference-hook route (0019), the Analytics importers for tokens and cost, and the activity importer. Missing: audit-log activity from the Compliance API, and a way to state the Claude account type so a source the plan cannot supply fails clearly at start-up.

## Decision
- `claude_compliance.py`: a record source like the others. One OBSERVED record per person and UTC day, facts only (`compliance_events`, `type_<name>`), no tokens, no cost, no `logical_key`, so the vendor-usage rollups cannot count it. Only `user_actor` activities are recorded. It depends on no particular activity type, because Anthropic's page does not list them all.
- `claude_account.py`: `CAPTAIN_CLAUDE_ACCOUNT_TYPE` (personal, team, enterprise). When set, the scheduler, the command-line importer and the hook configuration refuse what the type cannot supply. Unset means no check. It decides nothing about people or prompts: policy stays in the Core and OPA.
- No new service, table, endpoint, policy tier or decision type. The dashboards read the same events.

## Consequences
- Activity evidence for compliance review is available for Enterprise organisations once a Compliance Access Key exists. Live validation needs that key.
- The local hook and the inference hook can both check one Code-tab prompt on an Enterprise organisation. Kept on purpose (see the guide); the two records are labelled differently.
- Service roles (`claude-hook`, `desktop-agent`) still have no supported way to be created from the console; only the development seed scripts create them. Needs a product decision.
