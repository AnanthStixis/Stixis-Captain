package captain.decision_test

import rego.v1

import data.captain.decision

base_input(tier, autonomy) := {
	"request": {"channel": "API", "action": "MODEL_CALL", "coverage": "GOVERNED", "model": "claude-sonnet", "tool": null, "max_output_tokens": 1000},
	"register": {"id": "AI-1", "tier": tier, "autonomy": autonomy, "allowed_models": ["claude-sonnet"], "allowed_tools": ["jira.create_issue"]},
	"findings": [],
}

tool_input(tier, autonomy, tool) := object.union(base_input(tier, autonomy), {"request": {"channel": "MCP", "action": "TOOL_CALL", "coverage": "GOVERNED", "model": null, "tool": tool, "max_output_tokens": null}})

with_findings(inp, fs) := object.union(inp, {"findings": fs})

injection := [{"type": "INJECTION", "entity": "prompt_injection", "score": 0.9}]

test_allow_tier_3_and_4 if {
	# Regression for CTO F14: Tier 3–4 must not fall through to a deny.
	decision.result.decision == "ALLOW" with input as base_input("TIER_3", "A1")
	decision.result.decision == "ALLOW" with input as base_input("TIER_4", "A1")
}

test_model_not_allowed if {
	inp := object.union(base_input("TIER_2", "A2"), {"request": {"model": "other"}})
	decision.result.reason_code == "MODEL_NOT_ALLOWED" with input as inp
}

test_injection_blocked_tier_1_2 if {
	decision.result.reason_code == "INJECTION_DETECTED" with input as with_findings(base_input("TIER_1", "A1"), injection)
	decision.result.reason_code == "INJECTION_DETECTED" with input as with_findings(base_input("TIER_2", "A1"), injection)
}

test_injection_blocked_tier_3_logged_tier_4 if {
	decision.result.decision == "BLOCK" with input as with_findings(base_input("TIER_3", "A1"), injection)
	decision.result.decision == "ALLOW" with input as with_findings(base_input("TIER_4", "A1"), injection)
}

test_possible_injection_below_tier_3_threshold_is_allowed if {
	possible := [{"type": "INJECTION", "entity": "prompt_injection", "score": 0.6}]
	decision.result.decision == "ALLOW" with input as with_findings(base_input("TIER_3", "A1"), possible)
}

test_secret_blocked_with_specific_reason if {
	fs := [{"type": "SECRET", "entity": "AWS_ACCESS_KEY", "score": 1}]
	decision.result.reason_code == "SECRET_DETECTED" with input as with_findings(base_input("TIER_2", "A1"), fs)
}

test_secret_is_masked_at_tier_3_and_blocked_at_tier_2 if {
	fs := [{"type": "SECRET", "entity": "AWS_ACCESS_KEY", "score": 1}]
	r3 := decision.result with input as with_findings(base_input("TIER_3", "A1"), fs)
	r3.decision == "ALLOW_WITH_REDACTION"
	r3.reason_code == "SECRET_REDACTED"
	decision.result.reason_code == "SECRET_DETECTED" with input as with_findings(base_input("TIER_2", "A1"), fs)
}

test_pii_masked_tier_1_3_logged_tier_4 if {
	fs := [{"type": "PII", "entity": "EMAIL_ADDRESS", "score": 1}]
	decision.result.decision == "ALLOW_WITH_REDACTION" with input as with_findings(base_input("TIER_1", "A1"), fs)
	decision.result.decision == "ALLOW_WITH_REDACTION" with input as with_findings(base_input("TIER_3", "A1"), fs)
	decision.result.decision == "ALLOW" with input as with_findings(base_input("TIER_4", "A1"), fs)
}

test_output_cap_applied_when_missing if {
	inp := object.union(base_input("TIER_2", "A1"), {"request": {"max_output_tokens": null}})
	decision.result.decision == "ALLOW_WITH_LIMITS" with input as inp
	decision.result.limits.max_output_tokens == 4096 with input as inp
}

test_tool_not_allowlisted if {
	decision.result.reason_code == "TOOL_NOT_ALLOWED" with input as tool_input("TIER_2", "A2", "erp.create_po")
}

test_a3_tool_needs_approval_tier_2 if {
	decision.result.decision == "REQUIRE_APPROVAL" with input as tool_input("TIER_2", "A3", "jira.create_issue")
}

test_a2_tool_allowed if {
	decision.result.decision == "ALLOW" with input as tool_input("TIER_2", "A2", "jira.create_issue")
}

test_tier_3_approval_only_for_high_impact if {
	low := {"captain": {"tools": {"jira.create_issue": {"impact": "low"}}}}
	decision.result.decision == "ALLOW" with input as tool_input("TIER_3", "A3", "jira.create_issue") with data.captain.tools as low.captain.tools
	decision.result.decision == "REQUIRE_APPROVAL" with input as tool_input("TIER_3", "A3", "jira.create_issue")
}

test_observed_events if {
	inp := object.union(base_input("TIER_1", "A1"), {"request": {"coverage": "OBSERVED"}})
	decision.result.decision == "OBSERVE_ONLY" with input as inp
}

test_block_beats_redaction if {
	fs := array.concat(injection, [{"type": "PII", "entity": "EMAIL_ADDRESS", "score": 1}])
	decision.result.reason_code == "INJECTION_DETECTED" with input as with_findings(base_input("TIER_1", "A1"), fs)
}

test_result_always_names_version if {
	decision.result.policy_version == "0.7.0" with input as base_input("TIER_4", "A0")
}

test_registry_tool_impact_drives_tier_3_approval if {
	low := object.union(tool_input("TIER_3", "A3", "jira.create_issue"), {"tool": {"impact": "low", "risk": "LOW", "read_only": true}})
	decision.result.decision == "ALLOW" with input as low
	high := object.union(tool_input("TIER_3", "A3", "jira.create_issue"), {"tool": {"impact": "high", "risk": "HIGH", "read_only": false}})
	decision.result.decision == "REQUIRE_APPROVAL" with input as high
}

personal(score) := [{"type": "PERSONAL_USE", "entity": "EDUCATION", "score": score}]

test_personal_use_blocked_on_every_tier if {
	every t in ["TIER_1", "TIER_2", "TIER_3", "TIER_4"] {
		r := decision.result with input as with_findings(base_input(t, "A1"), personal(0.7))
		r.decision == "BLOCK"
		r.reason_code == "PERSONAL_USE_DETECTED"
		contains(r.explanation, "company policies")
	}
}

test_personal_use_below_threshold_allowed if {
	decision.result.decision == "ALLOW" with input as with_findings(base_input("TIER_2", "A1"), personal(0.4))
}

test_personal_use_unknown_topic_still_blocks if {
	fs := [{"type": "PERSONAL_USE", "entity": "SOMETHING_NEW", "score": 0.9}]
	r := decision.result with input as with_findings(base_input("TIER_3", "A1"), fs)
	contains(r.explanation, "company policies")
}

test_personal_use_can_be_set_to_log if {
	logging := object.union(data.captain.tiers.TIER_3, {"personal_use": "log"})
	decision.result.decision == "ALLOW" with input as with_findings(base_input("TIER_3", "A1"), personal(0.9))
		with data.captain.tiers.TIER_3 as logging
}

test_secret_reported_before_personal_use if {
	fs := array.concat(personal(0.9), [{"type": "SECRET", "entity": "AWS_ACCESS_KEY", "score": 1}])
	decision.result.reason_code == "SECRET_DETECTED" with input as with_findings(base_input("TIER_1", "A1"), fs)
}

test_personal_use_beats_masking if {
	fs := array.concat(personal(0.9), [{"type": "PII", "entity": "EMAIL_ADDRESS", "score": 1}])
	decision.result.reason_code == "PERSONAL_USE_DETECTED" with input as with_findings(base_input("TIER_1", "A1"), fs)
}

off_topic := [{"type": "NOT_WORK_RELATED", "entity": "NOT_WORK_RELATED", "score": 1}]

test_not_work_related_blocked_on_every_tier if {
	every t in ["TIER_1", "TIER_2", "TIER_3", "TIER_4"] {
		r := decision.result with input as with_findings(base_input(t, "A1"), off_topic)
		r.decision == "BLOCK"
		r.reason_code == "NOT_WORK_RELATED_BLOCKED"
		contains(r.explanation, "company policies")
	}
}

test_work_only_can_be_set_to_log if {
	logging := object.union(data.captain.tiers.TIER_3, {"work_only": "log"})
	decision.result.decision == "ALLOW" with input as with_findings(base_input("TIER_3", "A1"), off_topic)
		with data.captain.tiers.TIER_3 as logging
}

test_personal_use_is_the_reason_given_first if {
	fs := array.concat(off_topic, personal(0.9))
	r := decision.result with input as with_findings(base_input("TIER_3", "A1"), fs)
	r.reason_code == "PERSONAL_USE_DETECTED"
}

# ------------------------------------------------------------------ purpose governance
# Shipped mode is "log". These tests exercise enforcement, so they switch it on.
enforced := object.union(data.captain.tiers, {t: object.union(v, {"purpose": object.union(v.purpose, {"mode": "enforce"})}) |
	some t, v in data.captain.tiers
	t != "TIER_4"
})

web_input(tier) := object.union(base_input(tier, "A1"), {"request": {"channel": "BROWSER", "action": "WEB_SUBMIT", "model": null}, "principal": {"type": "APPLICATION"}})

assessment(label, conf) := {"label": label, "confidence": conf, "signals": [], "classifier": "t", "version": "t"}

with_purpose(inp, prompt) := object.union(inp, {"purpose": {"prompt": prompt}})

# What a tier does with a prompt that is not clearly work comes from data.json (purpose.unclear).
with_unclear(tier, v) := object.union(enforced, {tier: object.union(enforced[tier], {"purpose": object.union(enforced[tier].purpose, {"unclear": v})})})

test_purpose_work_is_allowed if {
	i := with_purpose(web_input("TIER_2"), assessment("WORK", 0.9))
	decision.result.decision == "ALLOW" with input as i with data.captain.tiers as enforced
	decision.result.reason_code == "ALLOWED" with input as i with data.captain.tiers as enforced
}

test_purpose_personal_is_blocked_on_every_enforcing_tier if {
	i := with_purpose(web_input("TIER_3"), assessment("PERSONAL", 0.9))
	decision.result.reason_code == "PURPOSE_PERSONAL_USE" with input as i with data.captain.tiers as enforced
	decision.result.decision == "BLOCK" with input as i with data.captain.tiers as enforced
	j := with_purpose(web_input("TIER_2"), assessment("PERSONAL", 0.9))
	decision.result.reason_code == "PURPOSE_PERSONAL_USE" with input as j with data.captain.tiers as enforced
}

test_purpose_unclear_is_blocked_on_tier_1_and_2 if {
	i := with_purpose(web_input("TIER_2"), assessment("UNCLEAR", 0.5))
	decision.result.decision == "BLOCK" with input as i with data.captain.tiers as enforced
	decision.result.reason_code == "PURPOSE_UNCLEAR" with input as i with data.captain.tiers as enforced
	k := with_purpose(web_input("TIER_1"), assessment("UNCLEAR", 0.5))
	decision.result.reason_code == "PURPOSE_UNCLEAR" with input as k with data.captain.tiers as enforced
}

test_purpose_unclear_is_allowed_on_tier_3 if {
	i := with_purpose(web_input("TIER_3"), assessment("UNCLEAR", 0.5))
	decision.result.decision == "ALLOW" with input as i with data.captain.tiers as enforced
	decision.result.purpose_shadow == "ALLOW" with input as i with data.captain.tiers as enforced
}

test_purpose_a_classifier_failure_follows_the_tier_unclear_setting if {
	f := assessment("UNCLEAR", 0.0)
	decision.result.reason_code == "PURPOSE_UNCLEAR" with input as with_purpose(web_input("TIER_2"), f) with data.captain.tiers as enforced
	decision.result.decision == "ALLOW" with input as with_purpose(web_input("TIER_3"), f) with data.captain.tiers as enforced
}

test_purpose_weak_personal_or_weak_work_counts_as_unclear if {
	decision.result.reason_code == "PURPOSE_UNCLEAR" with input as with_purpose(web_input("TIER_2"), assessment("PERSONAL", 0.75)) with data.captain.tiers as enforced
	decision.result.reason_code == "PURPOSE_UNCLEAR" with input as with_purpose(web_input("TIER_2"), assessment("WORK", 0.6)) with data.captain.tiers as enforced
}

test_purpose_unclear_handling_is_a_data_change if {
	i := with_purpose(web_input("TIER_3"), assessment("UNCLEAR", 0.5))
	decision.result.reason_code == "PURPOSE_UNCLEAR" with input as i with data.captain.tiers as with_unclear("TIER_3", "block")
	j := with_purpose(web_input("TIER_2"), assessment("UNCLEAR", 0.5))
	decision.result.decision == "ALLOW" with input as j with data.captain.tiers as with_unclear("TIER_2", "allow")
}

test_purpose_security_findings_still_come_first if {
	fs := [{"type": "SECRET", "entity": "AWS_ACCESS_KEY", "score": 1}]
	i := with_findings(with_purpose(web_input("TIER_2"), assessment("WORK", 0.95)), fs)
	decision.result.reason_code == "SECRET_DETECTED" with input as i with data.captain.tiers as enforced
}

test_purpose_work_with_personal_data_is_still_masked if {
	fs := [{"type": "PII", "entity": "EMAIL_ADDRESS", "score": 1}]
	i := with_findings(with_purpose(web_input("TIER_3"), assessment("WORK", 0.9)), fs)
	decision.result.decision == "ALLOW_WITH_REDACTION" with input as i with data.captain.tiers as enforced
}

test_purpose_tier_4_only_logs if {
	decision.result.decision == "ALLOW" with input as with_purpose(web_input("TIER_4"), assessment("PERSONAL", 0.95)) with data.captain.tiers as enforced
}

test_purpose_ignored_outside_the_listed_channels if {
	i := with_purpose(base_input("TIER_3", "A1"), assessment("PERSONAL", 0.95))
	decision.result.decision == "ALLOW" with input as i with data.captain.tiers as enforced
}

# ---- log mode (the shipped default): judged and recorded, never binding
test_purpose_log_mode_changes_no_decision_but_records_what_enforcement_would_do if {
	p := with_purpose(web_input("TIER_2"), assessment("PERSONAL", 0.9))
	decision.result.decision == "ALLOW" with input as p
	decision.result.purpose_shadow == "BLOCK" with input as p
	decision.result.purpose_mode == "log" with input as p
	u := with_purpose(web_input("TIER_2"), assessment("UNCLEAR", 0.5))
	decision.result.decision == "ALLOW" with input as u
	decision.result.purpose_shadow == "BLOCK" with input as u
	w := with_purpose(web_input("TIER_2"), assessment("WORK", 0.9))
	decision.result.purpose_shadow == "ALLOW" with input as w
}

test_purpose_shadow_is_empty_when_no_purpose_check_ran if {
	decision.result.purpose_shadow == "" with input as base_input("TIER_3", "A1")
}

# ---- one layer for every channel: policy data says where the check applies
api_input(tier, ptype) := object.union(with_purpose(base_input(tier, "A1"), assessment("PERSONAL", 0.95)), {"principal": {"type": ptype}})

with_applies(applies) := object.union(enforced, {"TIER_3": object.union(enforced.TIER_3, {"purpose": object.union(enforced.TIER_3.purpose, {"applies_to": applies})})})

# object.union merges maps, so it can add a channel but never take one away: to test a
# deployment that lists fewer channels than the shipped data, the list is replaced whole.
only_listed(applies) := object.union(object.remove(enforced, ["TIER_3"]), {"TIER_3": object.union(object.remove(enforced.TIER_3, ["purpose"]), {"purpose": object.union(object.remove(enforced.TIER_3.purpose, ["applies_to"]), {"applies_to": applies})})})

test_purpose_a_channel_that_is_not_listed_is_not_checked if {
	# a deployment that lists only BROWSER: the same personal prompt on the API channel is ignored
	only_browser := only_listed({"BROWSER": ["USER"]})
	decision.result.decision == "ALLOW" with input as api_input("TIER_3", "USER") with data.captain.tiers as only_browser
}

test_purpose_switching_a_channel_on_is_a_data_change if {
	on := with_applies({"API": ["USER"]})
	decision.result.reason_code == "PURPOSE_PERSONAL_USE" with input as api_input("TIER_3", "USER") with data.captain.tiers as on
	decision.result.decision == "BLOCK" with input as api_input("TIER_3", "USER") with data.captain.tiers as on
}

test_purpose_only_the_listed_kinds_of_caller_are_checked if {
	on := with_applies({"API": ["USER"]})
	decision.result.decision == "ALLOW" with input as api_input("TIER_3", "SERVICE_ACCOUNT") with data.captain.tiers as on
	decision.result.decision == "ALLOW" with input as api_input("TIER_3", "APPLICATION") with data.captain.tiers as on
	decision.result.decision == "ALLOW" with input as api_input("TIER_3", "AGENT") with data.captain.tiers as on
}

test_purpose_log_mode_applies_per_channel_too if {
	patched := object.union(data.captain.tiers, {"TIER_3": object.union(data.captain.tiers.TIER_3, {"purpose": object.union(data.captain.tiers.TIER_3.purpose, {"applies_to": {"API": ["USER"]}})})})
	decision.result.decision == "ALLOW" with input as api_input("TIER_3", "USER") with data.captain.tiers as patched
	decision.result.purpose_shadow == "BLOCK" with input as api_input("TIER_3", "USER") with data.captain.tiers as patched
}

# ------------------------------------------------------------ attribute rules (ADR-011)
person(attrs) := {"id": "ana@example.com", "type": "USER", "roles": ["developer"], "team_id": "payments", "attributes": attrs}

as_person(inp, attrs) := object.union(inp, {"principal": person(attrs)})

with_system_attrs(inp, attrs) := object.union(inp, {"register": {"attributes": attrs}})

hr_restricted := {
	"id": "hr-no-restricted-data",
	"effect": "block",
	"message": "AI systems with restricted data are not open to HR.",
	"when": [
		{"attr": "principal.department", "any_of": ["HR"]},
		{"attr": "register.data_classification", "any_of": ["restricted"]},
	],
}

eu_only := {
	"id": "eu-staff-only",
	"effect": "block",
	"message": "This AI system is for staff based in the EU.",
	"when": [
		{"attr": "register.residency", "any_of": ["eu"]},
		{"attr": "principal.location", "none_of": ["DE", "FR", "NL"]},
	],
}

contractor_tools := {
	"id": "contractor-tool-approval",
	"effect": "require_approval",
	"message": "Contractors need approval before an agent acts for them.",
	"when": [{"attr": "principal.employment", "any_of": ["contractor"]}],
}

test_attribute_rule_blocks_when_every_condition_holds if {
	inp := with_system_attrs(as_person(base_input("TIER_3", "A1"), {"department": "hr"}), {"data_classification": "Restricted"})
	r := decision.result with input as inp with data.captain.attribute_rules as [hr_restricted]
	r.decision == "BLOCK"
	r.reason_code == "ATTRIBUTE_RULE_BLOCKED"
	r.explanation == "AI systems with restricted data are not open to HR."
	"captain.rule.attr.hr-no-restricted-data" in r.policy_ids
}

test_attribute_rule_needs_all_conditions if {
	other_dept := with_system_attrs(as_person(base_input("TIER_3", "A1"), {"department": "finance"}), {"data_classification": "restricted"})
	decision.result.decision == "ALLOW" with input as other_dept with data.captain.attribute_rules as [hr_restricted]
	public := with_system_attrs(as_person(base_input("TIER_3", "A1"), {"department": "HR"}), {"data_classification": "internal"})
	decision.result.decision == "ALLOW" with input as public with data.captain.attribute_rules as [hr_restricted]
}

test_none_of_also_stops_people_with_no_value if {
	eu_system := with_system_attrs(base_input("TIER_3", "A1"), {"residency": "EU"})
	decision.result.decision == "ALLOW" with input as as_person(eu_system, {"location": "de"}) with data.captain.attribute_rules as [eu_only]
	decision.result.reason_code == "ATTRIBUTE_RULE_BLOCKED" with input as as_person(eu_system, {"location": "US"}) with data.captain.attribute_rules as [eu_only]
	decision.result.reason_code == "ATTRIBUTE_RULE_BLOCKED" with input as as_person(eu_system, {}) with data.captain.attribute_rules as [eu_only]
	decision.result.reason_code == "ATTRIBUTE_RULE_BLOCKED" with input as eu_system with data.captain.attribute_rules as [eu_only]
}

test_built_in_facts_can_be_used if {
	no_prod_agents := {"id": "no-prod-mcp", "effect": "block", "message": "No agents in production.", "when": [
		{"attr": "request.channel", "any_of": ["mcp"]},
		{"attr": "environment", "any_of": ["PRODUCTION"]},
		{"attr": "principal.role", "none_of": ["sre"]},
	]}
	prod_tool := as_person(object.union(tool_input("TIER_3", "A1", "jira.create_issue"), {"environment": "PRODUCTION"}), {})
	decision.result.reason_code == "ATTRIBUTE_RULE_BLOCKED" with input as prod_tool with data.captain.attribute_rules as [no_prod_agents]
	dev_tool := object.union(prod_tool, {"environment": "DEVELOPMENT"})
	decision.result.decision == "ALLOW" with input as dev_tool with data.captain.attribute_rules as [no_prod_agents]
}

test_first_matching_rule_wins if {
	inp := with_system_attrs(as_person(base_input("TIER_3", "A1"), {"department": "HR", "location": "US"}), {"data_classification": "restricted", "residency": "eu"})
	decision.result.explanation == "This AI system is for staff based in the EU." with input as inp with data.captain.attribute_rules as [eu_only, hr_restricted]
}

test_allowlists_still_come_first if {
	inp := object.union(as_person(base_input("TIER_3", "A1"), {"department": "HR"}), {"request": {"model": "other"}})
	decision.result.reason_code == "MODEL_NOT_ALLOWED" with input as inp with data.captain.attribute_rules as [hr_restricted]
}

test_approval_rule_holds_tool_calls_only if {
	tool := as_person(tool_input("TIER_3", "A1", "jira.create_issue"), {"employment": "Contractor"})
	r := decision.result with input as tool with data.captain.attribute_rules as [contractor_tools]
	r.decision == "REQUIRE_APPROVAL"
	r.explanation == "Contractors need approval before an agent acts for them."
	chat := as_person(base_input("TIER_3", "A1"), {"employment": "contractor"})
	decision.result.decision == "ALLOW" with input as chat with data.captain.attribute_rules as [contractor_tools]
}

test_a_rule_without_conditions_never_applies if {
	empty := {"id": "empty", "effect": "block", "message": "x", "when": []}
	decision.result.decision == "ALLOW" with input as base_input("TIER_3", "A1") with data.captain.attribute_rules as [empty]
}

test_no_rules_changes_nothing if {
	decision.result.decision == "ALLOW" with input as as_person(base_input("TIER_3", "A1"), {"department": "HR"})
}

own(tier, settings) := {"company_policy": {tier: settings}, "company_version": 4}

test_company_setting_replaces_the_standard_one if {
	inp := object.union(
		with_findings(base_input("TIER_3", "A1"), [{"type": "SECRET", "entity": "k", "score": 1}]),
		own("TIER_3", {"secrets": "block"}),
	)
	decision.result.reason_code == "SECRET_DETECTED" with input as inp
	decision.result.company_version == 4 with input as inp
}

test_company_settings_for_another_level_change_nothing if {
	inp := object.union(
		with_findings(base_input("TIER_3", "A1"), [{"type": "SECRET", "entity": "k", "score": 1}]),
		own("TIER_2", {"secrets": "block"}),
	)
	# TIER_3 keeps its own standard setting (secrets are masked there): TIER_2's block is not applied.
	decision.result.reason_code == "SECRET_REDACTED" with input as inp
}

test_company_cannot_change_the_model_list if {
	inp := object.union(
		object.union(base_input("TIER_3", "A1"), {"request": {"model": "other"}}),
		own("TIER_3", {"allowed_models": ["other"]}),
	)
	decision.result.reason_code == "MODEL_NOT_ALLOWED" with input as inp
}
