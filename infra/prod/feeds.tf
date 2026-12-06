# Live feeds (docs/M1-PLAN.md §7): scheduled Lambdas writing live/<feed>/*, see modules/feed.
# Packages are built by `lambdas/build.sh` before plan/apply.

resource "aws_sns_topic" "alerts" {
  name = "petit-paris-alerts"
}

# Email subscriptions stay "pending confirmation" until the link in the AWS email is clicked.
resource "aws_sns_topic_subscription" "alerts_email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.budget_email
}
