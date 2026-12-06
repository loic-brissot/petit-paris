terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Partial config: bucket comes from a git-ignored backend.hcl (see README).
  backend "s3" {
    key          = "prod/terraform.tfstate"
    region       = "eu-west-3"
    encrypt      = true
    use_lockfile = true
  }
}

# Run with AWS_PROFILE=petit-paris (a profile that assumes the petit-paris role).
provider "aws" {
  region = var.region

  default_tags {
    tags = {
      project    = "petit-paris"
      stack      = "prod"
      managed-by = "terraform"
    }
  }
}
