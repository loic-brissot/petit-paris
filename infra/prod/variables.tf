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

variable "guard_threshold_gb" {
  description = <<-EOT
    Kill switch: pause the site above this month-to-date CloudFront egress, in GiB (M2-PLAN §2,
    confirmed at 900, inside the 1 TB free tier). The pause email goes to budget_email through
    the petit-paris-alerts topic.
  EOT
  type        = number
  default     = 900
}

variable "guard_package" {
  description = "Guard deployment zip, built by lambdas/build.sh. A variable so validate works without it."
  type        = string
  default     = "../../lambdas/dist/guard.zip"
}
