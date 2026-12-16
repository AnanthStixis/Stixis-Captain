# Captain tier × autonomy decision policy.
#
# Input contract: backend/captain/core/policy/opa.py (build_input).
# Output: exactly one result object. Rules form a single ordered `else` chain so two
# rules can never both match (CTO F14), and every outcome names a specific reason.
package captain.decision

import rego.v1

# A company may change these settings for itself (ADR-017); the rest of a level is fixed.
company_settings := {
	"secrets", "pii", "injection", "injection_threshold", "personal_use", "work_only",
	"approval_scope", "approval_autonomy", "max_output_tokens", "streaming",
}

company_tier := object.filter(
	object.get(object.get(input, "company_policy", {}), input.register.tier, {}),
	company_settings,
)

tier := object.union(data.captain.tiers[input.register.tier], company_tier)

bundle := data.captain.bundle

# Tool impact comes from the Model/Tool Registry facts Captain sends in input.tool;
# a static data entry is a fallback; anything unknown is treated as high impact.
tool_impact := input.tool.impact if {
	input.tool.impact
} else := data.captain.tools[input.request.tool].impact if {
	input.request.tool
} else := "high"

secret_found if {
	some f in input.findings
	f.type == "SECRET"
}

injection_found if {
	some f in input.findings
	f.type == "INJECTION"
	f.score >= tier.injection_threshold
}

pii_found if {
	some f in input.findings
	f.type == "PII"
}

# Company AI is for work only (ADR-009). The classifiers only score; this decides.
personal_use_hits := [f |
	some f in input.findings
	f.type == "PERSONAL_USE"
	f.score >= tier.personal_use_threshold
]

personal_use_found if {
	tier.personal_use == "block"
	count(personal_use_hits) > 0
}

# Company AI is for the company's work only: a message with no sign of work is refused.
not_work_found if {
	tier.work_only == "block"
	some f in input.findings
	f.type == "NOT_WORK_RELATED"
}


# ---- Purpose governance (browser channel). The classifier only reports a label and a
# confidence; every threshold below lives in data.json, so tuning needs no code change.
# The purpose check applies to browser submits that came with a classifier verdict.
purpose_active if {
	input.purpose
	input.principal.type in tier.purpose.applies_to[input.request.channel]
}

# Mode "log" (the default): the verdict is judged and recorded, but changes no decision, so
# thresholds can be measured on real traffic first. Mode "enforce" makes it binding.
purpose_enforced if {
	purpose_active
	tier.purpose.mode == "enforce"
}

# Clearly personal: blocked.
purpose_personal if {
	purpose_active
	input.purpose.prompt.label == "PERSONAL"
	input.purpose.prompt.confidence >= tier.purpose.block_min
}

purpose_prompt_work if {
	input.purpose.prompt.label == "WORK"
	input.purpose.prompt.confidence >= tier.purpose.allow_min
}

# Not clearly work and not clearly personal: unclear, too weak to trust, or the classifier
# failed. `unclear` in data.json is what this tier does with it, the same fail mode as every
# other control: "block" for Tier 1-2 (what cannot be confirmed does not pass), "allow" for
# Tier 3-4 (it passes and the evidence records it).
purpose_doubtful if {
	purpose_active
	not purpose_prompt_work
	not purpose_personal
}

purpose_unclear_blocked if {
	purpose_doubtful
	tier.purpose.unclear == "block"
}

# What enforcement WOULD do, whatever the mode. Recorded in log mode so false blocks and
# bypasses can be measured before anything is enforced.
default purpose_shadow := ""

purpose_shadow := "BLOCK" if {
	purpose_active
	purpose_personal
} else := "BLOCK" if {
	purpose_unclear_blocked
} else := "ALLOW" if purpose_active


needs_approval if {
	input.request.action == "TOOL_CALL"
	input.register.autonomy in tier.approval_autonomy
	tier.approval_scope == "all"
}

needs_approval if {
	input.request.action == "TOOL_CALL"
	input.register.autonomy in tier.approval_autonomy
	tier.approval_scope == "high_impact"
	tool_impact == "high"
}

# Missing, null or non-numeric max_output_tokens all get the tier cap
# (`not x` alone is false for null in Rego, which would skip the cap).
output_capped if {
	input.request.action == "MODEL_CALL"
	not is_number(input.request.max_output_tokens)
}

output_capped if {
	input.request.action == "MODEL_CALL"
	input.request.max_output_tokens > tier.max_output_tokens
}

# ----------------------------------------------------------------- attribute rules
# Attribute rules (ADR-011) are written by the client in data.captain.attribute_rules and
# reviewed, signed and deployed like any other policy change. A rule applies when ALL its
# conditions hold; when several apply, the first in the list wins. Values are compared
# without regard to case. A fact that is missing has no value: `any_of` never matches it
# and `none_of` always does, so "only EU staff" also stops people with no location.
default attribute_rules := []

attribute_rules := data.captain.attribute_rules

in_principal := object.get(input, "principal", {})

in_register := object.get(input, "register", {})

in_request := object.get(input, "request", {})

builtin_facts := {
	"principal.id": object.get(in_principal, "id", null),
	"principal.type": object.get(in_principal, "type", null),
	"principal.role": object.get(in_principal, "roles", []),
	"principal.team": object.get(in_principal, "team_id", null),
	"register.id": object.get(in_register, "id", null),
	"register.tier": object.get(in_register, "tier", null),
	"register.autonomy": object.get(in_register, "autonomy", null),
	"request.channel": object.get(in_request, "channel", null),
	"request.action": object.get(in_request, "action", null),
	"request.model": object.get(in_request, "model", null),
	"request.tool": object.get(in_request, "tool", null),
	"environment": object.get(input, "environment", null),
	"project": object.get(input, "project_id", null),
	"application": object.get(input, "application_id", null),
}

as_list(v) := v if {
	is_array(v)
} else := [v]

lowered(vs) := {lower(v) | some v in as_list(vs); is_string(v)}

# The values a rule sees for a fact name, lower-cased; empty when the fact is missing.
values_of(name) := lowered(builtin_facts[name]) if {
	builtin_facts[name] != false
} else := lowered(object.get(object.get(in_principal, "attributes", {}), trim_prefix(name, "principal."), null)) if {
	startswith(name, "principal.")
} else := lowered(object.get(object.get(in_register, "attributes", {}), trim_prefix(name, "register."), null)) if {
	startswith(name, "register.")
} else := set()

condition_holds(c) if {
	is_array(c.any_of)
	count(values_of(c.attr) & lowered(c.any_of)) > 0
}

condition_holds(c) if {
	is_array(c.none_of)
	count(values_of(c.attr) & lowered(c.none_of)) == 0
}

rule_applies(rule) if {
	count(rule.when) > 0
	every c in rule.when {
		condition_holds(c)
	}
}

attribute_blocks := [rule |
	some rule in attribute_rules
	rule.effect == "block"
	rule_applies(rule)
]

# Approval holds a tool call until someone approves it; a model call cannot wait, so an
# approval rule never applies to one.
attribute_approvals := [rule |
	some rule in attribute_rules
	rule.effect == "require_approval"
	in_request.action == "TOOL_CALL"
	rule_applies(rule)
]

limits := {"max_output_tokens": tier.max_output_tokens, "streaming": tier.streaming}

tier_id := sprintf("captain.tier.%s", [input.register.tier])

out(decision, code, msg, rule) := {
	"decision": decision,
	"reason_code": code,
	"explanation": msg,
	"policy_ids": [tier_id, sprintf("captain.rule.%s", [rule])],
	"policy_bundle": bundle.name,
	"policy_version": bundle.version,
	"limits": limits,
	"purpose_shadow": purpose_shadow,
	"purpose_mode": purpose_mode,
	"company_version": object.get(input, "company_version", null),
}

default purpose_mode := ""

purpose_mode := tier.purpose.mode if purpose_active

result := out("OBSERVE_ONLY", "OBSERVED_ONLY", "Event was observed, not routed through Captain; no pre-enforcement was possible.", "coverage") if {
	input.request.coverage != "GOVERNED"
} else := out("BLOCK", "TOOL_NOT_ALLOWED", sprintf("Tool '%s' is not allowlisted for %s.", [input.request.tool, input.register.id]), "tool_allowlist") if {
	input.request.action == "TOOL_CALL"
	not input.request.tool in input.register.allowed_tools
} else := out("BLOCK", "MODEL_NOT_ALLOWED", sprintf("Model '%s' is not approved for %s.", [input.request.model, input.register.id]), "model_allowlist") if {
	input.request.action == "MODEL_CALL"
	not input.request.model in input.register.allowed_models
} else := out("BLOCK", "ATTRIBUTE_RULE_BLOCKED", attribute_blocks[0].message, sprintf("attr.%s", [attribute_blocks[0].id])) if {
	count(attribute_blocks) > 0
} else := out("BLOCK", "SECRET_DETECTED", sprintf("A secret or credential was detected; %s blocks secrets.", [input.register.tier]), "secrets") if {
	secret_found
	tier.secrets == "block"
} else := out("BLOCK", "INJECTION_DETECTED", sprintf("Prompt injection detected above the %s threshold.", [input.register.tier]), "injection") if {
	injection_found
	tier.injection == "block"
} else := out("BLOCK", "PERSONAL_USE_DETECTED", "Request blocked due to company policies.", "personal_use") if {
	personal_use_found
} else := out("BLOCK", "NOT_WORK_RELATED_BLOCKED", "Request blocked due to company policies.", "work_only") if {
	not_work_found
} else := out("BLOCK", "PURPOSE_PERSONAL_USE", "This looks like personal use. Company AI access is for work only.", "purpose_personal") if {
	purpose_enforced
	purpose_personal
} else := out("BLOCK", "PURPOSE_UNCLEAR", "It is not clear this is company work, so it was not sent.", "purpose_unclear") if {
	purpose_enforced
	purpose_unclear_blocked
} else := out("REQUIRE_APPROVAL", "APPROVAL_REQUIRED", attribute_approvals[0].message, sprintf("attr.%s", [attribute_approvals[0].id])) if {
	count(attribute_approvals) > 0
} else := out("REQUIRE_APPROVAL", "APPROVAL_REQUIRED", sprintf("%s actions on %s tools require human approval.", [input.register.autonomy, tool_impact]), "approval") if {
	needs_approval
} else := out("ALLOW_WITH_REDACTION", "SECRET_REDACTED", "A secret or credential will be masked before the request leaves Captain.", "secret_mask") if {
	secret_found
	tier.secrets == "mask"
} else := out("ALLOW_WITH_REDACTION", "PII_REDACTED", "Personal data will be masked before the request leaves Captain.", "pii_mask") if {
	pii_found
	tier.pii == "mask"
} else := out("ALLOW_WITH_LIMITS", "ALLOWED", sprintf("Allowed; output capped at %d tokens for %s.", [tier.max_output_tokens, input.register.tier]), "output_cap") if {
	output_capped
} else := out("ALLOW", "ALLOWED", "All policy checks passed.", "allow")

