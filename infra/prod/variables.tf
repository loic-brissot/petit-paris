variable "region" {
  type    = string
  default = "eu-west-3"
}

variable "github_oidc_sub_prefix" {
  description = <<-EOT
    GitHub OIDC `sub` prefix of the repository allowed to deploy. GitHub issues immutable subjects
    (owner@id/repo@id), which survive renames and can't be claimed by a re-created repo. Read it with:
    gh api repos/OWNER/REPO/actions/oidc/customization/sub --jq .sub_claim_prefix
  EOT
  type        = string
  default     = "repo:loic-brissot@44769626/petit-paris@1485384806"
}

variable "budget_email" {
  description = "Where AWS Budgets alerts go. Set in the git-ignored terraform.tfvars."
  type        = string
}

variable "budget_limit_usd" {
  type    = number
  default = 10
}
