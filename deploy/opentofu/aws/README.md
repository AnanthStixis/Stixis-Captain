# Captain on AWS: per-client install (ADR-014)

One installation per client, in the client's own AWS account. OpenTofu creates the AWS resources; the Helm chart (`deploy/helm/captain`, with `aws.enabled`) runs Captain on them. It mirrors `../azure`.

**Status:** `tofu fmt -check` passes, and the Helm chart lints and renders with AWS values. **`tofu validate` has not been run** (it needs `tofu init -backend=false`, which downloads the AWS provider), and nothing has been applied to a real account. Validate, then do a first install in a sandbox account before any client.

## What it creates

| Resource | Why |
|---|---|
| VPC across three zones: private subnets (nodes), database subnets (no route out), public subnets (NAT only), S3 gateway endpoint | Captain and its database never get public addresses |
| EKS (IAM access entries only, API server limited to `admin_cidrs`, Kubernetes Secrets encrypted with KMS, VPC CNI network policy, Pod Identity agent) | Runs the Helm chart; NetworkPolicy keeps provider egress to the gateway only |
| IAM role for the `captain` service account (EKS Pod Identity) | Pods get AWS credentials without any stored credential. It may sign, wrap, write and read anchors, and read two secrets; it cannot delete anchors |
| PostgreSQL 16 on RDS, private, TLS required, encrypted, backups **max 30 days**, no final snapshot | Captain's database. The 30-day cap keeps the erasure promise (ADR-005) |
| KMS keys: ledger (ECC_NIST_P256, sign only), secrets (symmetric, rotated yearly), EKS secrets | The ledger signing key never leaves KMS |
| Secrets Manager: database URL and key pepper | Synced into the `captain-secrets` Kubernetes Secret |
| S3 bucket with Object Lock, versioning, public access blocked, HTTPS only | Write-once ledger anchors. Captain refuses to start without Object Lock |
| CloudWatch log group for the EKS control plane | Platform logs (30 days). Evidence lives in the ledger, not here |

## Before the first install (once per client)

1. An S3 bucket for OpenTofu state in the client's account, with versioning on. State is also encrypted by OpenTofu itself.
2. A state passphrase (at least 16 characters) kept in the client's vault.
3. AWS credentials for someone who can create these resources and IAM roles in the account.
4. A container image built with the AWS libraries:
   `docker build --build-arg EXTRAS=aws -t <registry>/stixis/captain-backend:<tag> backend`
5. A signed policy bundle and its public key (ADR-003), as for Azure.

## Install

From `deploy/opentofu/aws`:

```powershell
Copy-Item clients\example.tfvars clients\acme.tfvars            # edit: account, client, region, admin_cidrs
Copy-Item clients\example.backend.hcl clients\acme.backend.hcl  # edit: the state bucket
$env:TF_VAR_state_passphrase = "<from the client's vault>"
tofu init -backend-config=clients\acme.backend.hcl
tofu plan -var-file=clients\acme.tfvars -out=acme.tfplan
tofu apply acme.tfplan
tofu output -raw helm_values > ..\..\helm\captain\clients-acme.values.yaml
```

Add the secrets OpenTofu does not create to Secrets Manager (provider API keys, the SSO client secret, `CAPTAIN_SESSION_SECRET`), list each under `aws.secrets` in the client values file, and add their ARNs to the pod role's `ReadSecrets` statement.

With `kubectl` pointed at the cluster (`aws eks update-kubeconfig --name <cluster_name> --region <region>`), install the Secrets Store CSI driver with `syncSecret.enabled=true` and its AWS provider (a version that supports Pod Identity). Then:

```powershell
kubectl create namespace captain
kubectl -n captain create configmap captain-policy-bundle --from-file=bundle.tar.gz
kubectl -n captain create configmap captain-policy-key --from-file=public.pem
helm upgrade --install captain ..\..\helm\captain -n captain -f ..\..\helm\captain\clients-acme.values.yaml --set image.repository=<registry>/stixis/captain-backend --set image.tag=<tag>
```

Run the database migrations once: `kubectl -n captain exec deploy/captain-admin -- alembic upgrade head`. Then check it as in `../azure/README.md` ("Check it").

## Notes and limits

- **Anchors cannot be deleted early.** Captain writes every anchor in S3 compliance mode for `anchor_retention_days` (at least 183). Nobody can delete one sooner, not even the account's root user, so after `tofu destroy` the anchor bucket stays until its last anchor expires. Remove it from state with `tofu state rm` before destroying a pilot.
- **Ledger key rotation:** KMS does not rotate signing keys. Create a new key, save the old key's public key as `awskms-<old key id>.pem` in the directory named by `CAPTAIN_LEDGER_PUBLIC_KEYS_DIR`, then set `CAPTAIN_LEDGER_KEY` to the new key's ARN. Old entries stay verifiable.
- **Database login:** the database URL uses the admin login. For production, create an application role with only the rights Captain needs.
- **Egress:** narrow `networkPolicy.providerEgress` and `networkPolicy.awsEgress` with an egress firewall, or add VPC interface endpoints for KMS, STS and Secrets Manager.
