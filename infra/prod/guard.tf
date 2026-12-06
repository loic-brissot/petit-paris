# Kill switch (docs/M2-PLAN.md §7 L4, docs/formats.md §2.1 "Pause and resume").
# petit-paris-guard runs hourly. Above guard_threshold_gb of month-to-date CloudFront egress it
# pauses the site and emails the alert topic. `bash infra/resume.sh` restores the live pointer.

locals {
  guard_name     = "petit-paris-guard"
  guard_package  = "${path.root}/../../lambdas/dist/guard.zip"
  guard_log      = "/aws/lambda/${local.guard_name}"
  guard_arn      = "arn:${local.partition}:lambda:${var.region}:${local.account_id}:function:${local.guard_name}"
  pointer_keys   = ["assets/current.json", "assets/current.live.json"]
  guard_schedule = "rate(1 hour)"
}

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "guard" {
  name                 = local.guard_name
  description          = "Lambda ${local.guard_name}: read egress, swap the build pointer, invalidate it, alert"
  assume_role_policy   = data.aws_iam_policy_document.lambda_trust.json
  permissions_boundary = local.boundary_arn
}

data "aws_iam_policy_document" "guard" {
  statement {
    sid       = "ReadEgress"
    actions   = ["cloudwatch:GetMetricData"]
    resources = ["*"] # no resource-level permissions
  }

  statement {
    sid       = "SwapPointer"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = [for k in local.pointer_keys : "${aws_s3_bucket.web.arn}/${k}"]
  }

  statement {
    sid       = "InvalidatePointer"
    actions   = ["cloudfront:CreateInvalidation"]
    resources = [aws_cloudfront_distribution.web.arn]
  }

  statement {
    sid       = "Alert"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.alerts.arn]
  }

  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.guard.arn}:*"]
  }
}

resource "aws_iam_role_policy" "guard" {
  name   = "guard"
  role   = aws_iam_role.guard.id
  policy = data.aws_iam_policy_document.guard.json
}

resource "aws_cloudwatch_log_group" "guard" {
  name              = local.guard_log
  retention_in_days = 14
}

resource "aws_lambda_function" "guard" {
  function_name    = local.guard_name
  description      = "Kill switch: pause the site above ${var.guard_threshold_gb} GiB of monthly egress"
  role             = aws_iam_role.guard.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "guard_lambda.handler.handler"
  filename         = local.guard_package
  source_code_hash = filebase64sha256(local.guard_package)
  memory_size      = 128
  timeout          = 30

  # Read-modify-write on current.json: two runs must never overlap.
  reserved_concurrent_executions = 1

  environment {
    variables = {
      BUCKET          = aws_s3_bucket.web.bucket
      DISTRIBUTION_ID = aws_cloudfront_distribution.web.id
      TOPIC_ARN       = aws_sns_topic.alerts.arn
      THRESHOLD_GB    = tostring(var.guard_threshold_gb)
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.guard.name
  }

  depends_on = [aws_iam_role_policy.guard]
}

data "aws_iam_policy_document" "scheduler_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "guard_scheduler" {
  name                 = "${local.guard_name}-scheduler"
  description          = "EventBridge Scheduler invokes ${local.guard_name}"
  assume_role_policy   = data.aws_iam_policy_document.scheduler_trust.json
  permissions_boundary = local.boundary_arn
}

data "aws_iam_policy_document" "guard_scheduler" {
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [local.guard_arn]
  }
}

resource "aws_iam_role_policy" "guard_scheduler" {
  name   = "invoke"
  role   = aws_iam_role.guard_scheduler.id
  policy = data.aws_iam_policy_document.guard_scheduler.json
}

resource "aws_scheduler_schedule" "guard" {
  name                = local.guard_name
  description         = "Runs ${local.guard_name} ${local.guard_schedule}"
  schedule_expression = local.guard_schedule

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.guard.arn
    role_arn = aws_iam_role.guard_scheduler.arn

    # The next hourly run supersedes a missed one.
    retry_policy {
      maximum_retry_attempts       = 0
      maximum_event_age_in_seconds = 300
    }
  }

  depends_on = [aws_iam_role_policy.guard_scheduler]
}

# A failing guard is a silent kill switch: alert on the first error.
resource "aws_cloudwatch_metric_alarm" "guard_errors" {
  alarm_name          = "${local.guard_name}-errors"
  alarm_description   = "${local.guard_name}: the kill switch failed in the last 2 hours"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.guard.function_name }
  statistic           = "Sum"
  period              = 7200
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}
