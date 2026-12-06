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

module "velib" {
  source      = "./modules/feed"
  name        = "velib"
  description = "Vélib' GBFS → live/velib/{stations,latest}.json + hourly history"
  package     = "${path.root}/../../lambdas/dist/velib.zip"
  handler     = "velib_feed.handler.handler"
  schedule    = "rate(1 minute)"
  timeout_s   = 40
  memory_mb   = 256 # 128 MB peaks at ~100 MB parsing station_information

  # Reads its previous latest.json to diff: two runs must never overlap.
  reserved_concurrency = 1

  bucket          = aws_s3_bucket.web.bucket
  bucket_arn      = aws_s3_bucket.web.arn
  alarm_topic_arn = aws_sns_topic.alerts.arn
}

module "weather" {
  source      = "./modules/feed"
  name        = "weather"
  description = "Open-Meteo current weather → live/weather/latest.json"
  package     = "${path.root}/../../lambdas/dist/weather.zip"
  handler     = "weather_feed.handler.handler"
  schedule    = "rate(15 minutes)"
  timeout_s   = 20

  # 4 runs per hour: alarm when 2 of them fail.
  alarm_errors   = 2
  alarm_period_s = 3600

  bucket          = aws_s3_bucket.web.bucket
  bucket_arn      = aws_s3_bucket.web.arn
  alarm_topic_arn = aws_sns_topic.alerts.arn
}
