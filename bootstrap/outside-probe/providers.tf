terraform {
  # 1.10: S3-native state locking (`use_lockfile`).
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.75.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "2.8.1"
    }
  }
  # Same bucket, region and settings in every module under bootstrap/; only the
  # key differs. Credentials come from the environment, see scripts/tofu.sh.
  backend "s3" {
    bucket       = "ned-si-homelab-tofu-state"
    key          = "bootstrap/outside-probe/terraform.tfstate"
    region       = "eu-central-1"
    encrypt      = true
    use_lockfile = true
  }
  # Client-side encryption of state and plans, as in every module: the state
  # holds the ping URL.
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
  region = var.region
  default_tags {
    tags = {
      Project = "homelab"
      Managed = "opentofu"
    }
  }
}
