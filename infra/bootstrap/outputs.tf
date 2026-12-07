output "state_bucket" {
  value = aws_s3_bucket.tfstate.bucket
}

output "petit_paris_role_arn" {
  value = aws_iam_role.petit_paris.arn
}

output "petit_paris_admin_role_arn" {
  value = aws_iam_role.petit_paris_admin.arn
}

output "operator_user_name" {
  value = aws_iam_user.operator.name
}

output "operator_mfa_serial" {
  description = "ARN of the virtual MFA device to create for the operator (infra/login.sh derives the same ARN)."
  value       = local.operator_mfa_serial
}

output "github_oidc_provider_arn" {
  value = aws_iam_openid_connect_provider.github.arn
}

output "permissions_boundary_arn" {
  value = aws_iam_policy.boundary.arn
}
