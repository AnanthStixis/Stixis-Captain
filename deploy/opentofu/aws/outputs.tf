# Everything the Helm install needs (none of these is a secret).

output "cluster_name" {
  value = aws_eks_cluster.captain.name
}

output "region" {
  value = var.region
}

output "pod_role_arn" {
  description = "The role Captain's pods run as (EKS Pod Identity, service account captain)"
  value       = aws_iam_role.pods.arn
}

output "captain_ledger_key" {
  description = "Helm env CAPTAIN_LEDGER_KEY (a key ARN: a rotation is a new key and a new key id)"
  value       = "awskms:${aws_kms_key.ledger.arn}"
}

output "captain_secrets_key" {
  description = "Helm env CAPTAIN_SECRETS_KEY (company AI keys entered on the dashboard)"
  value       = "awskms:${aws_kms_key.secrets.arn}"
}

output "captain_worm" {
  description = "Helm env CAPTAIN_WORM"
  value       = "s3:${aws_s3_bucket.anchors.bucket}"
}

output "captain_worm_retention_days" {
  value = tostring(var.anchor_retention_days)
}

output "postgres_address" {
  value = aws_db_instance.captain.address
}

output "database_cidr" {
  description = "Helm: networkPolicy.databaseCidr (the three database subnets)"
  value       = local.db_block
}

output "secret_names" {
  description = "Secrets Manager names synced into the captain-secrets Kubernetes Secret"
  value = {
    CAPTAIN_DATABASE_URL = aws_secretsmanager_secret.database_url.name
    CAPTAIN_KEY_PEPPER   = aws_secretsmanager_secret.pepper.name
  }
}

output "helm_values" {
  description = "Paste into clients/<client>.values.yaml (see deploy/opentofu/aws/README.md)."
  value = yamlencode({
    serviceAccount = { name = var.service_account }
    aws = {
      enabled = true
      region  = var.region
      secrets = {
        CAPTAIN_DATABASE_URL = aws_secretsmanager_secret.database_url.name
        CAPTAIN_KEY_PEPPER   = aws_secretsmanager_secret.pepper.name
      }
    }
    env = {
      AWS_REGION                  = var.region
      CAPTAIN_LEDGER_KEY          = "awskms:${aws_kms_key.ledger.arn}"
      CAPTAIN_WORM                = "s3:${aws_s3_bucket.anchors.bucket}"
      CAPTAIN_WORM_RETENTION_DAYS = tostring(var.anchor_retention_days)
      CAPTAIN_SECRETS_KEY         = "awskms:${aws_kms_key.secrets.arn}"
    }
    networkPolicy = { databaseCidr = local.db_block }
  })
}
