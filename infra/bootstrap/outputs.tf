output "state_bucket" {
  value = aws_s3_bucket.tfstate.bucket
}

output "petit_paris_role_arn" {
  value = aws_iam_role.petit_paris.arn
}

output "github_oidc_provider_arn" {
  value = aws_iam_openid_connect_provider.github.arn
}

output "permissions_boundary_arn" {
  value = aws_iam_policy.boundary.arn
}
