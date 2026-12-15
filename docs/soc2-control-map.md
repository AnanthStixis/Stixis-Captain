# SOC 2 control-to-evidence map (draft)

Written 2026-12-11 from the repository. It is a working list for the SOC 2 track, **not** an assessment and not a claim of compliance. No auditor has reviewed it. Criteria are named by their Trust Services Criteria number with a short description in our own words; check each against the AICPA text with the auditor.

SOC 2 is about how Stixis **operates** a service over time. Captain's features supply some of the controls and their evidence; the rest are company processes that code cannot provide.

**State:** **Product** = Captain enforces or records it. **Partly** = a mechanism or a written procedure exists but is not operated or proven. **Gap** = nothing yet.

## Proposed scope (to decide)
- **Criteria:** Security (CC1 to CC9) first. Availability, Confidentiality and Privacy only if clients ask.
- **System:** the Stixis control plane and shared Captain. A dedicated install in a client's own subscription or account is run under the client's controls; agree this split in contracts.
- **Report type:** Type I (design at a date), then Type II (operation over a period).

## Security (common criteria)

| Criterion | What it asks (short) | State | Evidence available today | Still needed |
|---|---|---|---|---|
| CC1 Control environment | Ethics, oversight, accountability | Gap | `.github/CODEOWNERS` (placeholder team names) | Named owners, code of conduct, org chart, background checks, training records |
| CC2 Communication | Policies and responsibilities communicated | Partly | `docs/guides/`, `docs/runbooks.md`, `docs/adr/` | Security policy set, staff acknowledgements, a way for clients to report incidents |
| CC3 Risk assessment | Risks identified and reviewed | Partly | `docs/threat-model.md` (draft, not reviewed), ADR "left over" and "not done" notes | Risk register with owners and review dates, fraud risk |
| CC4 Monitoring | Controls checked, failures followed up | Partly | `/metrics`, OpenTelemetry spans, alerts, ledger verify | Scheduled control reviews, internal audit, recorded follow-up. Metrics collector not deployed by the chart |
| CC5 Control activities | Controls selected and put into policy | Partly | Policy as code in `policies/` with signed bundles | Written control matrix with owners and frequency |
| CC6.1 to CC6.3 Logical access | Authentication, roles, joiners and leavers | Partly | OIDC single sign-on with roles (`api/admin_sso.py`), admin changes in the evidence ledger, key expiry and revocation | Quarterly access reviews, MFA enforced at the identity provider, leaver checklist. The platform admin key is one shared secret |
| CC6.4 Physical access | Facilities | Gap (inherited) | Cloud provider | The provider's SOC 2 report on file and reviewed |
| CC6.6 to CC6.7 Boundaries and transit | Network protection, encryption | Partly | Helm `NetworkPolicy`, private database subnets (`deploy/opentofu`), TLS to the database | Applied to a real account, TLS at the edge, egress firewall |
| CC6.8 Malicious software | Prevent and detect | Gap | Pinned dependency versions, gitleaks job | Dependency and image scanning, patching schedule, endpoint protection |
| CC7.1 to CC7.2 Detection | Vulnerabilities and anomalies | Partly | Alerts to e-mail, Teams, ServiceNow | Vulnerability scanning, log retention and review, on-call rota. Penetration test not done |
| CC7.3 to CC7.5 Incidents | Respond and recover | Partly | `docs/runbooks.md`, `docs/break-glass.md` | Incident response plan with severities, notification times, a rehearsal record |
| CC8.1 Change management | Changes authorised, tested, approved | **Gap in operation** | Tests, `.github/workflows/ci.yml`, CODEOWNERS | CI runs only when started by hand. Direct pushes to `main` have bypassed its pull request rule. Require pull requests, review and CI, with no bypass |
| CC9 Risk mitigation and vendors | Business disruption, suppliers | Gap | Vendor usage export (`/admin/v1/vendor-risk`) is for clients' vendors, not ours | Supplier list (cloud, model providers) with reviews, continuity plan, insurance |

## Availability, Confidentiality, Processing integrity, Privacy

| Area | State | Evidence | Still needed |
|---|---|---|---|
| Availability: capacity and recovery | Partly | `scripts/restore_drill.py`, runbook section 7 | Backups on a real deployment, dated restore drills, load test, recovery targets |
| Confidentiality: retention and disposal | Partly | Metadata-only ledger, company data destroy with archive, secrets wrapped by KMS or Key Vault | A retention schedule; the ledger itself has no retention setting (FR-12) |
| Processing integrity: complete and accurate records | Product | Hash chain, signatures, write-once anchors, idempotent imports and settlement | Dated verify results kept as evidence |
| Privacy: notice and rights | Partly | Erasure (ADR-005), masking before providers | Privacy notice, data processing agreements, records of requests |

## Evidence to start collecting now
A Type II report covers a period, so records missing at the start cannot be recreated:
1. Pull request, review and CI result for every change to `main`.
2. Quarterly access review of the cloud, GitHub, the database owner role and Captain roles.
3. A monthly ledger verify result and a quarterly restore drill result.
4. An incident log, including "no incidents" periods, and each break-glass use.
5. Supplier reviews and staff security training records.

## Decisions needed
1. Who owns the SOC 2 track, and which auditor or compliance tool.
2. Scope and criteria (above).
3. Turn on enforced branch protection and CI on every pull request.
