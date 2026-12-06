variable "region" {
  type    = string
  default = "eu-west-3"
}

variable "github_repository" {
  description = "owner/name of the GitHub repository allowed to deploy through OIDC."
  type        = string
  default     = "loic-brissot/petit-paris"
}

variable "operator_arns" {
  description = "IAM principals allowed to assume the petit-paris role. Defaults to the identity running this apply."
  type        = list(string)
  default     = []
}
