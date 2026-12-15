# ADR-011: Attribute rules (ABAC)

- Status: Accepted 2026-12-10. Built and tested with unit tests, OPA tests and a real local OPA; not yet tried in a browser.
- Related: ADR-003 (signed policy bundles), ADR-009 (personal use)
- Source: `IMPLEMENTATION_PLAN.md` §7, E3 ("Captain Core: ABAC").

## Requirement
The tier rules treat every person and every AI system of one risk tier alike. Clients also need rules on *who* is asking and *what data* a system handles, for example:
- People in HR may not use AI systems that handle restricted data.
- An AI system that keeps data in the EU is only for staff based in the EU.
- A contractor's agent needs approval before it runs a tool.
- No agent tool calls in production, except for the SRE team.

## Decision
1. **Attributes on people and AI systems.** Both carry up to 20 attributes: short `name = value` facts such as `department = HR`, `location = DE` or `data_classification = restricted`.
   - Names are lower-case letters, digits and `_`, at most 40 characters. Values are text of at most 100 characters.
   - Administrators set them on the **Users** and **AI register** pages. Every change is recorded in the evidence (`user.changed`, `register.changed`) with the new values.
   - Names that are built-in facts cannot be attributes: `id`, `type`, `role` and `team` for people; `id`, `tier` and `autonomy` for AI systems.
   - A person's attributes are stored in `principals.attributes` (migration 0014). An AI system's are part of its register document, so they need no migration.
2. **Rules are policy, so they live in the signed bundle.** Rules are written in `attribute_rules` in `policies/captain/data.json` and go through the same review, signing and deployment as every other policy change (ADR-003). The console shows them and can test them; it cannot change them.
3. **Rule shape.** Each rule has an `id`, an `effect`, the `message` people see, an optional `description`, and `when`: one to ten conditions that must all hold.
   - A condition names a fact (`attr`) and either `any_of` (the fact has one of these values) or `none_of` (it has none of them).
   - Facts are `principal.<attribute>`, `register.<attribute>` and the built-in facts: `principal.id`, `principal.type`, `principal.role`, `principal.team`, `register.id`, `register.tier`, `register.autonomy`, `request.channel`, `request.action`, `request.model`, `request.tool`, `environment`, `project` and `application`.
   - Values are compared without regard to case.
   - **Missing means no value:** `any_of` never matches a missing fact and `none_of` always does. So "only for EU staff", written as `location none_of [DE, FR, ...]`, also stops people whose location is not recorded. It fails closed.
4. **Effects.**
   - `block` refuses the request with the reason `ATTRIBUTE_RULE_BLOCKED` and the rule's message.
   - `require_approval` holds a **tool call** for approval, like the tier's approval rule. A model call cannot wait for an approver, so an approval rule never applies to one.
5. **Where rules sit in the decision.** After the observed-only check and the model and tool allowlists, and before the guardrail checks. Approval rules come just before the tier's own approval rule. When several rules apply, the first in the list decides. The decision names the rule as `captain.rule.attr.<id>`.
6. **Checked before signing.** `python -m captain.policy_bundle` refuses to sign rules that are malformed (unknown fields, unknown facts, empty conditions, duplicate ids). OPA would otherwise load them and they would never match. The Rego also ignores a rule with no conditions.
7. **No rules, no change.** The shipped bundle (0.6.0) has an empty list, so nothing changes until a client adds rules.

## Not done
- Attributes are typed in by administrators. Reading them from the identity provider (SCIM or sign-in claims such as `department`) is not built.
- No rule editor in the console: rules change only through the policy repository, by design (ADR-003).
- Attribute rules do not apply to observed-only usage (vendor imports, desktop inventory). That usage was not routed through Captain, so nothing can be refused.
