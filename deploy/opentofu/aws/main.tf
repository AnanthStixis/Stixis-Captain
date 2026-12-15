data "aws_partition" "current" {}

data "aws_availability_zones" "available" {
  state = "available"
}

resource "random_string" "suffix" {
  length  = 4
  upper   = false
  special = false
}

locals {
  name      = "cpt-${var.client}-${var.environment}"
  prod      = var.environment == "prod"
  partition = data.aws_partition.current.partition
  azs       = slice(data.aws_availability_zones.available.names, 0, 3)
  nat_count = local.prod ? 3 : 1 # prod: one NAT gateway per zone
  # Three /24 database subnets inside one /22, so the Helm NetworkPolicy needs one CIDR.
  db_block = cidrsubnet(var.vpc_cidr, 6, 12) # 10.40.48.0/22 for 10.40.0.0/16
}

# ----------------------------------------------------------------------------- network
resource "aws_vpc" "captain" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "vpc-${local.name}" }
}

# Nodes and pods: private, one /20 per zone.
resource "aws_subnet" "private" {
  count             = 3
  vpc_id            = aws_vpc.captain.id
  cidr_block        = cidrsubnet(var.vpc_cidr, 4, count.index)
  availability_zone = local.azs[count.index]
  tags = {
    Name                              = "snet-${local.name}-private-${count.index}"
    "kubernetes.io/role/internal-elb" = "1"
  }
}

# PostgreSQL: no route out of the VPC at all.
resource "aws_subnet" "database" {
  count             = 3
  vpc_id            = aws_vpc.captain.id
  cidr_block        = cidrsubnet(local.db_block, 2, count.index)
  availability_zone = local.azs[count.index]
  tags              = { Name = "snet-${local.name}-database-${count.index}" }
}

# NAT gateways and any public load balancer only.
resource "aws_subnet" "public" {
  count             = 3
  vpc_id            = aws_vpc.captain.id
  cidr_block        = cidrsubnet(var.vpc_cidr, 8, 64 + count.index)
  availability_zone = local.azs[count.index]
  tags = {
    Name                     = "snet-${local.name}-public-${count.index}"
    "kubernetes.io/role/elb" = "1"
  }
}

resource "aws_internet_gateway" "captain" {
  vpc_id = aws_vpc.captain.id
  tags   = { Name = "igw-${local.name}" }
}

resource "aws_eip" "nat" {
  count  = local.nat_count
  domain = "vpc"
  tags   = { Name = "eip-${local.name}-nat-${count.index}" }
}

resource "aws_nat_gateway" "captain" {
  count         = local.nat_count
  allocation_id = aws_eip.nat[count.index].id
  subnet_id     = aws_subnet.public[count.index].id
  tags          = { Name = "nat-${local.name}-${count.index}" }
  depends_on    = [aws_internet_gateway.captain]
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.captain.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.captain.id
  }
  tags = { Name = "rt-${local.name}-public" }
}

resource "aws_route_table_association" "public" {
  count          = 3
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table" "private" {
  count  = 3
  vpc_id = aws_vpc.captain.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.captain[min(count.index, local.nat_count - 1)].id
  }
  tags = { Name = "rt-${local.name}-private-${count.index}" }
}

resource "aws_route_table_association" "private" {
  count          = 3
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private[count.index].id
}

resource "aws_route_table" "database" {
  vpc_id = aws_vpc.captain.id # local routes only
  tags   = { Name = "rt-${local.name}-database" }
}

resource "aws_route_table_association" "database" {
  count          = 3
  subnet_id      = aws_subnet.database[count.index].id
  route_table_id = aws_route_table.database.id
}

# Anchor writes reach S3 without leaving AWS's network.
resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.captain.id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = aws_route_table.private[*].id
  tags              = { Name = "vpce-${local.name}-s3" }
}

# --------------------------------------------------------------------------- KMS keys
# KMS keys live in FIPS-validated HSMs; their private material never leaves KMS.

# The ledger signing key: Captain sends a digest, gets a signature (CAPTAIN_LEDGER_KEY).
resource "aws_kms_key" "ledger" {
  description              = "Captain ${local.name}: signs ledger entries"
  customer_master_key_spec = "ECC_NIST_P256"
  key_usage                = "SIGN_VERIFY"
  deletion_window_in_days  = 30
}

resource "aws_kms_alias" "ledger" {
  name          = "alias/${local.name}-ledger"
  target_key_id = aws_kms_key.ledger.key_id
}

# Wraps the per-key data keys of company AI keys entered on the dashboard
# (CAPTAIN_SECRETS_KEY). Rotation keeps earlier key material, so old keys still unwrap.
resource "aws_kms_key" "secrets" {
  description             = "Captain ${local.name}: wraps company AI keys"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "secrets" {
  name          = "alias/${local.name}-secrets"
  target_key_id = aws_kms_key.secrets.key_id
}

# Encrypts Kubernetes Secrets (including captain-secrets) inside EKS.
resource "aws_kms_key" "eks" {
  description             = "Captain ${local.name}: encrypts Kubernetes Secrets"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

# ------------------------------------------------------------------------- monitoring
resource "aws_cloudwatch_log_group" "eks" {
  name              = "/aws/eks/eks-${local.name}/cluster"
  retention_in_days = 30 # platform logs; evidence lives in the ledger, not here
}

# --------------------------------------------------------------------------------- EKS
resource "aws_iam_role" "cluster" {
  name = "${local.name}-eks-cluster"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
    }]
  })
}

resource "aws_iam_role_policy_attachment" "cluster" {
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonEKSClusterPolicy"
}

resource "aws_iam_role_policy" "cluster_kms" {
  name = "encrypt-kubernetes-secrets"
  role = aws_iam_role.cluster.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["kms:Encrypt", "kms:Decrypt", "kms:ListGrants", "kms:DescribeKey"]
      Resource = aws_kms_key.eks.arn
    }]
  })
}

resource "aws_eks_cluster" "captain" {
  name                      = "eks-${local.name}"
  role_arn                  = aws_iam_role.cluster.arn
  version                   = var.kubernetes_version
  enabled_cluster_log_types = ["api", "audit", "authenticator"]

  access_config {
    authentication_mode                         = "API" # IAM access entries only
    bootstrap_cluster_creator_admin_permissions = true
  }

  vpc_config {
    subnet_ids              = aws_subnet.private[*].id
    endpoint_private_access = true
    endpoint_public_access  = true
    public_access_cidrs     = var.admin_cidrs
  }

  encryption_config {
    provider {
      key_arn = aws_kms_key.eks.arn
    }
    resources = ["secrets"]
  }

  depends_on = [
    aws_iam_role_policy_attachment.cluster,
    aws_iam_role_policy.cluster_kms,
    aws_cloudwatch_log_group.eks,
  ]
}

resource "aws_iam_role" "nodes" {
  name = "${local.name}-eks-nodes"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "nodes" {
  for_each = toset([
    "AmazonEKSWorkerNodePolicy",
    "AmazonEKS_CNI_Policy",
    "AmazonEC2ContainerRegistryReadOnly",
  ])
  role       = aws_iam_role.nodes.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/${each.value}"
}

resource "aws_eks_node_group" "captain" {
  cluster_name    = aws_eks_cluster.captain.name
  node_group_name = "captain"
  node_role_arn   = aws_iam_role.nodes.arn
  subnet_ids      = aws_subnet.private[*].id
  instance_types  = [var.node_instance_type]

  scaling_config {
    desired_size = var.node_count
    min_size     = var.node_count
    max_size     = var.node_count * 2
  }

  update_config {
    max_unavailable = 1
  }

  depends_on = [aws_iam_role_policy_attachment.nodes]

  lifecycle {
    ignore_changes = [scaling_config[0].desired_size]
  }
}

# Enforces the Helm chart's NetworkPolicy (egress to providers from the gateway only).
resource "aws_eks_addon" "vpc_cni" {
  cluster_name                = aws_eks_cluster.captain.name
  addon_name                  = "vpc-cni"
  configuration_values        = jsonencode({ enableNetworkPolicy = "true" })
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"
}

# Pods get AWS credentials for their service account; nothing is stored.
resource "aws_eks_addon" "pod_identity" {
  cluster_name = aws_eks_cluster.captain.name
  addon_name   = "eks-pod-identity-agent"
  depends_on   = [aws_eks_node_group.captain]
}

# The role Captain's pods run as.
resource "aws_iam_role" "pods" {
  name = "${local.name}-pods"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
    }]
  })
}

resource "aws_eks_pod_identity_association" "captain" {
  cluster_name    = aws_eks_cluster.captain.name
  namespace       = var.kubernetes_namespace
  service_account = var.service_account
  role_arn        = aws_iam_role.pods.arn
}

# Pods: sign with the ledger key, wrap AI keys, write and read anchors (never delete),
# read the two secrets.
resource "aws_iam_role_policy" "pods" {
  name = "captain"
  role = aws_iam_role.pods.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SignLedgerEntries"
        Effect   = "Allow"
        Action   = ["kms:Sign", "kms:GetPublicKey"]
        Resource = aws_kms_key.ledger.arn
      },
      {
        Sid       = "WrapCompanyAiKeys"
        Effect    = "Allow"
        Action    = ["kms:Encrypt", "kms:Decrypt"]
        Resource  = aws_kms_key.secrets.arn
        Condition = { StringEquals = { "kms:EncryptionContext:purpose" = "captain-dek" } }
      },
      {
        Sid      = "WriteAnchorsOnce"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:PutObjectRetention", "s3:GetObject"]
        Resource = "${aws_s3_bucket.anchors.arn}/*"
      },
      {
        Sid      = "ListAnchors"
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetBucketObjectLockConfiguration"]
        Resource = aws_s3_bucket.anchors.arn
      },
      {
        Sid      = "ReadSecrets"
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
        Resource = [aws_secretsmanager_secret.database_url.arn, aws_secretsmanager_secret.pepper.arn]
      },
    ]
  })
}

# -------------------------------------------------------------------------- PostgreSQL
resource "aws_db_subnet_group" "captain" {
  name       = "db-${local.name}"
  subnet_ids = aws_subnet.database[*].id
}

resource "aws_security_group" "postgres" {
  name        = "sg-${local.name}-postgres"
  description = "PostgreSQL: reachable from the EKS cluster only"
  vpc_id      = aws_vpc.captain.id
}

resource "aws_vpc_security_group_ingress_rule" "postgres" {
  security_group_id            = aws_security_group.postgres.id
  referenced_security_group_id = aws_eks_cluster.captain.vpc_config[0].cluster_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_db_parameter_group" "captain" {
  name   = "pg-${local.name}"
  family = "postgres16"
  parameter {
    name  = "rds.force_ssl" # TLS required
    value = "1"
  }
}

resource "random_password" "postgres" {
  length  = 40
  special = false # goes into a URL
}

resource "aws_db_instance" "captain" {
  identifier                 = "psql-${local.name}-${random_string.suffix.result}"
  engine                     = "postgres"
  engine_version             = "16"
  instance_class             = var.postgres_instance_class
  allocated_storage          = var.postgres_storage_gb
  storage_type               = "gp3"
  storage_encrypted          = true
  db_name                    = "captain"
  username                   = "captainadmin"
  password                   = random_password.postgres.result
  db_subnet_group_name       = aws_db_subnet_group.captain.name
  vpc_security_group_ids     = [aws_security_group.postgres.id]
  parameter_group_name       = aws_db_parameter_group.captain.name
  multi_az                   = var.postgres_multi_az
  publicly_accessible        = false
  backup_retention_period    = var.backup_retention_days
  auto_minor_version_upgrade = true
  copy_tags_to_snapshot      = true
  deletion_protection        = local.prod
  # No final snapshot and no cross-region backup copy: a copy that outlives the backup
  # retention would break the erasure promise (ADR-005).
  skip_final_snapshot = true
}

# ---------------------------------------------------------------------- Secrets Manager
# Synced into the Kubernetes Secret `captain-secrets` by the Secrets Store CSI driver.
resource "aws_secretsmanager_secret" "database_url" {
  name                    = "captain/${local.name}/database-url"
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret_version" "database_url" {
  secret_id = aws_secretsmanager_secret.database_url.id
  secret_string = format(
    "postgresql+psycopg://%s:%s@%s:5432/%s?sslmode=require",
    aws_db_instance.captain.username,
    random_password.postgres.result,
    aws_db_instance.captain.address,
    aws_db_instance.captain.db_name,
  )
}

resource "random_id" "pepper" {
  byte_length = 32
}

resource "aws_secretsmanager_secret" "pepper" {
  name                    = "captain/${local.name}/key-pepper"
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret_version" "pepper" {
  secret_id     = aws_secretsmanager_secret.pepper.id
  secret_string = random_id.pepper.hex
}

# ----------------------------------------------------------- write-once ledger anchors
# Captain refuses to start unless Object Lock is on (S3ObjectLockWormStore), and writes
# every anchor in compliance mode for anchor_retention_days.
resource "aws_s3_bucket" "anchors" {
  bucket              = "${local.name}-anchors-${random_string.suffix.result}"
  object_lock_enabled = true
}

resource "aws_s3_bucket_versioning" "anchors" {
  bucket = aws_s3_bucket.anchors.id
  versioning_configuration {
    status = "Enabled"
  }
}

# A safety net for objects written without their own retention (Captain's have one).
resource "aws_s3_bucket_object_lock_configuration" "anchors" {
  bucket = aws_s3_bucket.anchors.id
  rule {
    default_retention {
      mode = "GOVERNANCE"
      days = var.anchor_retention_days
    }
  }
  depends_on = [aws_s3_bucket_versioning.anchors]
}

resource "aws_s3_bucket_public_access_block" "anchors" {
  bucket                  = aws_s3_bucket.anchors.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "anchors" {
  bucket = aws_s3_bucket.anchors.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "anchors" {
  bucket = aws_s3_bucket.anchors.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256" # anchors hold hashes only, no personal data
    }
  }
}

resource "aws_s3_bucket_policy" "anchors" {
  bucket = aws_s3_bucket.anchors.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "HttpsOnly"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.anchors.arn, "${aws_s3_bucket.anchors.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.anchors]
}
