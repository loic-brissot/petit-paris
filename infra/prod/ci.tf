# GitHub Actions on main deploys the web app: write site/*, invalidate the CDN. Nothing else.

data "aws_iam_policy_document" "ci_deploy_trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.oidc_provider]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["${var.github_oidc_sub_prefix}:ref:refs/heads/main"]
    }
  }
}

resource "aws_iam_role" "ci_deploy" {
  name                 = "petit-paris-ci-deploy"
  description          = "GitHub Actions (main) deploys the web app"
  assume_role_policy   = data.aws_iam_policy_document.ci_deploy_trust.json
  permissions_boundary = local.boundary_arn
  max_session_duration = 3600
}

data "aws_iam_policy_document" "ci_deploy" {
  statement {
    sid       = "ListSite"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.web.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["site/", "site/*"]
    }
  }

  statement {
    sid       = "WriteSite"
    actions   = ["s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.web.arn}/site/*"]
  }

  statement {
    sid       = "Invalidate"
    actions   = ["cloudfront:CreateInvalidation", "cloudfront:GetInvalidation"]
    resources = [aws_cloudfront_distribution.web.arn]
  }
}

resource "aws_iam_role_policy" "ci_deploy" {
  name   = "deploy-site"
  role   = aws_iam_role.ci_deploy.id
  policy = data.aws_iam_policy_document.ci_deploy.json
}

# GitHub Actions on main publishes the pipeline's baked builds: write assets/v{build}/ and
# assets/current.json, prune old builds. No CDN invalidation (builds are immutable, the pointer
# has a 30 s TTL), no access to site/ or live/.

resource "aws_iam_role" "ci_publish_assets" {
  name                 = "petit-paris-ci-publish-assets"
  description          = "GitHub Actions (main) publishes pipeline builds to assets/"
  assume_role_policy   = data.aws_iam_policy_document.ci_deploy_trust.json
  permissions_boundary = local.boundary_arn
  max_session_duration = 3600
}

data "aws_iam_policy_document" "ci_publish_assets" {
  statement {
    sid       = "ListAssets"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.web.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["assets/", "assets/*"]
    }
  }

  statement {
    sid       = "WriteAssets"
    actions   = ["s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.web.arn}/assets/*"]
  }

  statement {
    sid       = "ReadPointer"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.web.arn}/assets/current.json"]
  }
}

resource "aws_iam_role_policy" "ci_publish_assets" {
  name   = "publish-assets"
  role   = aws_iam_role.ci_publish_assets.id
  policy = data.aws_iam_policy_document.ci_publish_assets.json
}
