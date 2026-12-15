# ADR-014: AWS as a second cloud for client installs

- Status: Accepted 2026-12-10. Captain's AWS key and storage code is tested with fakes; the OpenTofu module passes `tofu fmt` only (not `tofu validate`); the Helm chart lints and renders with AWS values. Nothing applied to a real account.
- Related: ADR-003 (signed policy), ADR-005 (erasure), ADR-007 (product model)
- Source: `IMPLEMENTATION_PLAN.md` §7, E3 ("fleet ops and a second cloud").

## Decision
1. **Same shape as Azure.** One install per client in the client's own account: `deploy/opentofu/aws` creates the network, EKS, RDS PostgreSQL, KMS keys, Secrets Manager and the anchor bucket. The same Helm chart runs Captain, with `aws.enabled`.
2. **No stored credentials.** Pods get AWS credentials from EKS Pod Identity. The chart opens egress to the node's Pod Identity agent (169.254.170.23, port 80) and HTTPS for KMS and S3.
3. **Captain settings.**
   - `CAPTAIN_LEDGER_KEY=awskms:<key ARN>`: an ECC_NIST_P256 KMS key for signing. Captain fetches the public key at start and refuses any other key type. The ledger key id is `awskms-<key id>`.
   - `CAPTAIN_SECRETS_KEY=awskms:<key ARN>`: a symmetric KMS key wraps company AI keys, with a fixed encryption context. The pod role may use it only with that context.
   - `CAPTAIN_WORM=s3:<bucket>`: S3 Object Lock (already supported).
   - A key must be named by its ARN, never an alias, which could be moved to another key.
4. **Secrets** reach the pods through the Secrets Store CSI driver and its AWS provider, as Key Vault secrets do on Azure.

## Consequences
- An image for AWS is built with `--build-arg EXTRAS=aws`.
- Anchors are written in compliance mode, so a pilot's anchor bucket outlives `tofu destroy` until its anchors expire.

## Not done
- `tofu validate` and a first install in a sandbox account.
- VPC interface endpoints for KMS, STS and Secrets Manager (traffic goes through the NAT gateway today).
