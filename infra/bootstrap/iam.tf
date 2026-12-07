# ---------------------------------------------------------------------------------------------
# Permissions boundary: the ceiling for every role the petit-paris role creates (CI, Lambdas).
# ---------------------------------------------------------------------------------------------

data "aws_iam_policy_document" "boundary" {
  statement {
    sid       = "ProjectBucketObjects"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.project_bucket}/*"]
  }

  statement {
    sid       = "ProjectBucketList"
    actions   = ["s3:ListBucket"]
    resources = [local.project_bucket]
  }

  statement {
    sid       = "CloudFrontInvalidation"
    actions   = ["cloudfront:CreateInvalidation", "cloudfront:GetInvalidation"]
    resources = ["arn:${local.partition}:cloudfront::${local.account_id}:distribution/*"]
  }

  statement {
    sid       = "LambdaLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["arn:${local.partition}:logs:${var.region}:${local.account_id}:log-group:/aws/lambda/petit-paris-*:*"]
  }

  statement {
    sid       = "ProjectParameters"
    actions   = ["ssm:GetParameter", "ssm:GetParameters"]
    resources = ["arn:${local.partition}:ssm:${var.region}:${local.account_id}:parameter/petit-paris/*"]
  }

  statement {
    sid       = "DecryptParametersViaSsm"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }

  # Kill switch (M2 L4): the guard reads CloudFront egress and emails the alert topic.
  # GetMetricData has no resource-level permissions.
  statement {
    sid       = "ReadMetrics"
    actions   = ["cloudwatch:GetMetricData"]
    resources = ["*"]
  }

  statement {
    sid       = "PublishProjectTopics"
    actions   = ["sns:Publish"]
    resources = ["arn:${local.partition}:sns:${var.region}:${local.account_id}:petit-paris-*"]
  }

  # EventBridge Scheduler roles invoke the feed Lambdas.
  statement {
    sid       = "InvokeProjectFunctions"
    actions   = ["lambda:InvokeFunction"]
    resources = ["arn:${local.partition}:lambda:${var.region}:${local.account_id}:function:petit-paris-*"]
  }
}

resource "aws_iam_policy" "boundary" {
  name        = "petit-paris-boundary"
  description = "Permissions boundary for roles created by the petit-paris role"
  policy      = data.aws_iam_policy_document.boundary.json
}

# ---------------------------------------------------------------------------------------------
# petit-paris: the least-privilege role that applies infra/prod.
# Not matched by role/petit-paris-* so it can never modify itself.
# ---------------------------------------------------------------------------------------------

data "aws_iam_policy_document" "petit_paris_trust" {
  # The project operator, only with an MFA-backed session (infra/login.sh).
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "AWS"
      identifiers = [aws_iam_user.operator.arn]
    }
    condition {
      test     = "Bool"
      variable = "aws:MultiFactorAuthPresent"
      values   = ["true"]
    }
    condition {
      test     = "NumericLessThan"
      variable = "aws:MultiFactorAuthAge"
      values   = [tostring(local.mfa_max_age)]
    }
  }

  # Migration only (see README): the previous operator, no MFA. Empty once the migration is done.
  dynamic "statement" {
    for_each = length(var.legacy_operator_arns) > 0 ? [1] : []
    content {
      actions = ["sts:AssumeRole", "sts:SetSourceIdentity"]
      principals {
        type        = "AWS"
        identifiers = var.legacy_operator_arns
      }
    }
  }
}

resource "aws_iam_role" "petit_paris" {
  name                 = "petit-paris"
  description          = "Applies the petit-paris prod stack (least privilege)"
  assume_role_policy   = data.aws_iam_policy_document.petit_paris_trust.json
  max_session_duration = 3600
}

data "aws_iam_policy_document" "petit_paris" {
  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.tfstate.arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["prod/*"]
    }
  }

  statement {
    sid       = "StateObjects"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.tfstate.arn}/prod/*"]
  }

  statement {
    sid       = "ProjectBucket"
    actions   = ["s3:*"]
    resources = [local.project_bucket, "${local.project_bucket}/*"]
  }

  statement {
    sid = "CloudFront"
    actions = [
      "cloudfront:*Distribution*",
      "cloudfront:*OriginAccessControl*",
      "cloudfront:*ResponseHeadersPolicy*",
      "cloudfront:*CachePolicy*",
      "cloudfront:ListCachePolicies",
      "cloudfront:ListResponseHeadersPolicies",
      "cloudfront:*Invalidation*",
      "cloudfront:TagResource",
      "cloudfront:UntagResource",
      "cloudfront:ListTagsForResource",
    ]
    resources = ["*"]
  }

  statement {
    sid = "ProjectRolesBounded"
    actions = [
      "iam:CreateRole",
      "iam:PutRolePolicy",
      "iam:PutRolePermissionsBoundary",
    ]
    resources = [local.project_roles]
    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [local.boundary_arn]
    }
  }

  statement {
    sid = "ProjectRolesManage"
    actions = [
      "iam:GetRole",
      "iam:UpdateRole",
      "iam:UpdateRoleDescription",
      "iam:UpdateAssumeRolePolicy",
      "iam:DeleteRole",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:GetRolePolicy",
      "iam:DeleteRolePolicy",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
    ]
    resources = [local.project_roles]
  }

  statement {
    sid       = "PassProjectRolesToServices"
    actions   = ["iam:PassRole"]
    resources = [local.project_roles]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["lambda.amazonaws.com", "scheduler.amazonaws.com"]
    }
  }

  statement {
    sid       = "ReadBoundary"
    actions   = ["iam:GetPolicy", "iam:GetPolicyVersion"]
    resources = [local.boundary_arn]
  }

  statement {
    sid       = "Budgets"
    actions   = ["budgets:ViewBudget", "budgets:ModifyBudget", "budgets:ListTagsForResource", "budgets:TagResource", "budgets:UntagResource"]
    resources = ["arn:${local.partition}:budgets::${local.account_id}:budget/petit-paris-*"]
  }

  # petit-paris-admin matches role/petit-paris-*, so fence it off explicitly: only an account
  # admin may change it (see access.tf).
  statement {
    sid       = "NeverTouchTheAdminRole"
    effect    = "Deny"
    actions   = ["iam:*"]
    resources = [local.admin_role_arn]
  }

  statement {
    sid       = "NeverEscapeTheBoundary"
    effect    = "Deny"
    actions   = ["iam:DeleteRolePermissionsBoundary"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "petit_paris" {
  name   = "manage-project"
  role   = aws_iam_role.petit_paris.id
  policy = data.aws_iam_policy_document.petit_paris.json
}
