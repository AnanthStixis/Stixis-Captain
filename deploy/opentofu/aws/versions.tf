# Stixis Captain on AWS, one installation per client (ADR-014). Mirrors ../azure.
# OpenTofu >= 1.10: state is encrypted client-side before it reaches the backend, because
# it holds generated secrets (database password, key pepper), and S3 locks it natively.
terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # Remote state in the client's own S3 bucket. Per client:
  #   tofu init -backend-config=clients/<client>.backend.hcl
  backend "s3" {}

  encryption {
    key_provider "pbkdf2" "state" {
      passphrase = var.state_passphrase
    }
    method "aes_gcm" "state" {
      keys = key_provider.pbkdf2.state
    }
    state {
      method   = method.aes_gcm.state
      enforced = true
    }
    plan {
      method   = method.aes_gcm.state
      enforced = true
    }
  }
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id] # never apply a client's install to another account

  default_tags {
    tags = merge(var.tags, {
      app         = "stixis-captain"
      client      = var.client
      environment = var.environment
      managed_by  = "opentofu"
    })
  }
}
