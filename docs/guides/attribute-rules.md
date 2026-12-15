# Attribute rules: allow or stop AI use by department, location or data

Attribute rules stop a request, or hold an agent's tool call for approval, based on who is asking, which AI system they use and what they ask for. Decisions and limits: `docs/adr/0011-attribute-rules.md`.

## 1. Give people and AI systems attributes
- **People:** **Users** → edit a person → **Attributes**, one per line, for example:
  ```
  department = HR
  location = DE
  employment = contractor
  ```
- **AI systems:** **AI register** → edit the system → **Attributes**, for example `data_classification = restricted` or `residency = eu`.

Every change is recorded in the evidence. Names are lower-case letters, digits and `_`.

## 2. Write the rules in the policy repository
Rules are in `policies/captain/data.json`, under `attribute_rules`. They are reviewed, signed and deployed like every other policy change. Example:

```json
"attribute_rules": [
  {
    "id": "hr-no-restricted-data",
    "effect": "block",
    "message": "AI systems with restricted data are not open to HR.",
    "description": "Agreed with the DPO in May.",
    "when": [
      { "attr": "principal.department", "any_of": ["HR"] },
      { "attr": "register.data_classification", "any_of": ["restricted"] }
    ]
  },
  {
    "id": "eu-staff-only",
    "effect": "block",
    "message": "This AI system is for staff based in the EU.",
    "when": [
      { "attr": "register.residency", "any_of": ["eu"] },
      { "attr": "principal.location", "none_of": ["DE", "FR", "NL", "IE"] }
    ]
  },
  {
    "id": "contractor-tool-approval",
    "effect": "require_approval",
    "message": "Contractors need approval before an agent acts for them.",
    "when": [{ "attr": "principal.employment", "any_of": ["contractor"] }]
  },
  {
    "id": "no-production-agents",
    "effect": "block",
    "message": "Agents may not run tools in production.",
    "when": [
      { "attr": "request.action", "any_of": ["TOOL_CALL"] },
      { "attr": "environment", "any_of": ["PRODUCTION"] },
      { "attr": "principal.role", "none_of": ["sre"] }
    ]
  }
]
```

How a rule reads:
- A rule applies when **all** its conditions hold. When several apply, the **first** in the list decides.
- `any_of`: the fact has one of the values. `none_of`: it has none of them. Case does not matter.
- A missing fact has no value. So `none_of` also matches people with nothing recorded: "EU staff only" stops someone whose location is unknown.
- `block` refuses with the rule's message (reason `ATTRIBUTE_RULE_BLOCKED`). `require_approval` holds **tool calls** only; it never applies to a chat or model call.
- Facts you can test:
  - `principal.<attribute>`: a person's attribute.
  - `register.<attribute>`: an AI system's attribute.
  - Built in: `principal.id`, `principal.type`, `principal.role`, `principal.team`, `register.id`, `register.tier`, `register.autonomy`, `request.channel`, `request.action`, `request.model`, `request.tool`, `environment`, `project`, `application`.

## 3. Check, sign and deploy
1. `opa test policies/`: add a test for each new rule in `policies/captain/decision_test.rego`.
2. `python -m captain.policy_bundle --policies ../policies --key signing.pem --out bundle.tar.gz`. It refuses malformed rules and names what is wrong.
3. Deploy the signed bundle as usual.

## 4. Test it on the console
**Policy** lists the rules that are active. In **What would the policy decide?**, fill in the person's and the AI system's attributes, then **Ask the policy**. Nothing is executed, charged or recorded.
