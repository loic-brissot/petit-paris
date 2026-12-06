# ---------------------------------------------------------------------------------------------
# M1 live feeds: lets the petit-paris role manage the feed Lambdas, their schedules, logs,
# error alarms and the alert topic. Everything is scoped to petit-paris-* names.
# Kept in its own inline policy so other tracks can widen the role without touching it.
# ---------------------------------------------------------------------------------------------

locals {
  region_account = "${var.region}:${local.account_id}"
}

data "aws_iam_policy_document" "petit_paris_feeds" {
  statement {
    sid     = "Functions"
    actions = ["lambda:*"]
    resources = [
      "arn:${local.partition}:lambda:${local.region_account}:function:petit-paris-*",
      "arn:${local.partition}:lambda:${local.region_account}:function:petit-paris-*:*",
    ]
  }

  statement {
    sid       = "Schedules"
    actions   = ["scheduler:*"]
    resources = ["arn:${local.partition}:scheduler:${local.region_account}:schedule/*/petit-paris-*"]
  }

  statement {
    sid     = "LogGroups"
    actions = ["logs:*"]
    resources = [
      "arn:${local.partition}:logs:${local.region_account}:log-group:/aws/lambda/petit-paris-*",
      "arn:${local.partition}:logs:${local.region_account}:log-group:/aws/lambda/petit-paris-*:*",
    ]
  }

  statement {
    sid       = "Alarms"
    actions   = ["cloudwatch:PutMetricAlarm", "cloudwatch:DeleteAlarms", "cloudwatch:TagResource", "cloudwatch:UntagResource", "cloudwatch:ListTagsForResource"]
    resources = ["arn:${local.partition}:cloudwatch:${local.region_account}:alarm:petit-paris-*"]
  }

  statement {
    sid       = "AlertTopics"
    actions   = ["sns:*"]
    resources = ["arn:${local.partition}:sns:${local.region_account}:petit-paris-*"]
  }

  # Read-only calls that do not support resource-level permissions.
  statement {
    sid       = "Describe"
    actions   = ["logs:DescribeLogGroups", "cloudwatch:DescribeAlarms", "lambda:GetAccountSettings"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "petit_paris_feeds" {
  name   = "manage-feeds"
  role   = aws_iam_role.petit_paris.id
  policy = data.aws_iam_policy_document.petit_paris_feeds.json
}
