# Captain tier × autonomy decision policy.
#
# Input contract: backend/captain/core/policy/opa.py (build_input).
# Output: exactly one result object. Rules form a single ordered `else` chain so two
# rules can never both match (CTO F14), and every outcome names a specific reason.
package captain.decision

import rego.v1

tier := data.captain.tiers[input.register.tier]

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

personal_use_words := concat(", ", sort({word |
	some f in personal_use_hits
	word := object.get(data.captain.personal_use_topics, f.entity, "a personal topic")
}))

# Only coding and technical use is allowed where the tier says so.
non_technical_found if {
	tier.non_technical == "block"
	some f in input.findings
	f.type == "NON_TECHNICAL"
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
} else := out("BLOCK", "SECRET_DETECTED", sprintf("A secret or credential was detected; %s blocks secrets.", [input.register.tier]), "secrets") if {
	secret_found
	tier.secrets == "block"
} else := out("BLOCK", "INJECTION_DETECTED", sprintf("Prompt injection detected above the %s threshold.", [input.register.tier]), "injection") if {
	injection_found
	tier.injection == "block"

} else := out("BLOCK", "PERSONAL_USE_DETECTED", sprintf("Blocked: this looks like personal use (%s). Company AI access through Captain is for work only. If this request is for your work, please contact your Captain administrator.", [personal_use_words]), "personal_use") if {
	personal_use_found
} else := out("BLOCK", "NON_TECHNICAL_BLOCKED", "Blocked: only coding, programming and technical requests are allowed through Captain. If this request is technical, please say what code, system or tool it is about.", "non_technical") if {
	non_technical_found

} else := out("BLOCK", "PURPOSE_PERSONAL_USE", "This looks like personal use. Company AI access is for work only.", "purpose_personal") if {
	purpose_enforced
	purpose_personal
} else := out("BLOCK", "PURPOSE_UNCLEAR", "It is not clear this is company work, so it was not sent.", "purpose_unclear") if {
	purpose_enforced
	purpose_unclear_blocked

} else := out("REQUIRE_APPROVAL", "APPROVAL_REQUIRED", sprintf("%s actions on %s tools require human approval.", [input.register.autonomy, tool_impact]), "approval") if {
	needs_approval
} else := out("ALLOW_WITH_REDACTION", "PII_REDACTED", "Personal data will be masked before the request leaves Captain.", "pii_mask") if {
	pii_found
	tier.pii == "mask"
} else := out("ALLOW_WITH_LIMITS", "ALLOWED", sprintf("Allowed; output capped at %d tokens for %s.", [tier.max_output_tokens, input.register.tier]), "output_cap") if {
	output_capped
} else := out("ALLOW", "ALLOWED", "All policy checks passed.", "allow")

