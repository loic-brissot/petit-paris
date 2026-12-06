variable "region" {
  type    = string
  default = "eu-west-3"
}

variable "github_repository" {
  description = "owner/name of the GitHub repository whose main branch may deploy."
  type        = string
  default     = "loic-brissot/petit-paris"
}

variable "budget_email" {
  description = "Where AWS Budgets alerts go. Set in the git-ignored terraform.tfvars."
  type        = string
}

variable "budget_limit_usd" {
  type    = number
  default = 10
}
