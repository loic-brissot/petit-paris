# ---------------------------------------------------------------------------------------------
# M2 kill switch (docs/M2-PLAN.md §7 L4). The guard Lambda, its schedule, logs and alarm are
# already covered by feeds.tf (petit-paris-* names); its role's ceiling is the boundary in iam.tf
# (GetMetricData, sns:Publish). This only lets the operator read the egress metric the guard reads,
# to check it without an admin profile.
# ---------------------------------------------------------------------------------------------

data "aws_iam_policy_document" "petit_paris_guard" {
  statement {
    sid       = "ReadEgressMetric"
    actions   = ["cloudwatch:GetMetricData", "cloudwatch:GetMetricStatistics"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "petit_paris_guard" {
  name   = "read-guard-metrics"
  role   = aws_iam_role.petit_paris.id
  policy = data.aws_iam_policy_document.petit_paris_guard.json
}
