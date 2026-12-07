variable "region" {
  type    = string
  default = "eu-west-3"
}

variable "legacy_operator_arns" {
  description = "Migration only: IAM principals that may still assume the petit-paris role without MFA. Leave empty once petit-paris-operator works (see README)."
  type        = list(string)
  default     = []
}
