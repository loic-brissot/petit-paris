output "web_bucket" {
  value = aws_s3_bucket.web.bucket
}

output "distribution_id" {
  value = aws_cloudfront_distribution.web.id
}

output "site_url" {
  value = "https://${aws_cloudfront_distribution.web.domain_name}"
}

output "ci_deploy_role_arn" {
  value = aws_iam_role.ci_deploy.arn
}

output "ci_publish_assets_role_arn" {
  value = aws_iam_role.ci_publish_assets.arn
}

output "guard_function" {
  value = aws_lambda_function.guard.function_name
}
