terraform {
  required_version = ">= 1.10.0"

  backend "s3" {
    bucket       = "cloudrescue-terraform-state-888583764374-us-east-1"
    key          = "cloudrescue/dsql/production/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.28.0"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "CloudRescue"
      Environment = "production"
      ManagedBy   = "Terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

resource "aws_dsql_cluster" "production" {
  deletion_protection_enabled = true

  tags = {
    Name = "cloudrescue-production"
  }

  lifecycle {
    prevent_destroy = true

    precondition {
      condition     = data.aws_caller_identity.current.account_id == var.expected_account_id
      error_message = "Refusing to manage the production DSQL cluster in an unexpected AWS account."
    }
  }
}
