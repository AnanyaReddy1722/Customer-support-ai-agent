# Logs: api, web and caddy containers ship to CloudWatch with the awslogs driver.
resource "aws_cloudwatch_log_group" "app" {
  name              = local.log_group
  retention_in_days = 14
}

resource "aws_sns_topic" "alerts" {
  name = "${var.project}-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alert_email != "" ? 1 : 0
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# Self-healing: a failed *system* status check (host hardware) → EC2 auto-recovery onto
# new hardware with the same EBS volume, IP and instance id.
resource "aws_cloudwatch_metric_alarm" "system_check" {
  alarm_name          = "${var.project}-system-status-check"
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed_System"
  dimensions          = { InstanceId = aws_instance.app.id }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 2
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  alarm_actions = [
    "arn:${data.aws_partition.current.partition}:automate:${var.region}:ec2:recover",
    aws_sns_topic.alerts.arn,
  ]
}

# A failed *instance* status check (kernel/OS hung) → reboot. Containers come back via
# their restart policies.
resource "aws_cloudwatch_metric_alarm" "instance_check" {
  alarm_name          = "${var.project}-instance-status-check"
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed_Instance"
  dimensions          = { InstanceId = aws_instance.app.id }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  alarm_actions = [
    "arn:${data.aws_partition.current.partition}:automate:${var.region}:ec2:reboot",
    aws_sns_topic.alerts.arn,
  ]
}

resource "aws_cloudwatch_metric_alarm" "cpu" {
  alarm_name          = "${var.project}-cpu-high"
  namespace           = "AWS/EC2"
  metric_name         = "CPUUtilization"
  dimensions          = { InstanceId = aws_instance.app.id }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  threshold           = 85
  comparison_operator = "GreaterThanThreshold"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# Application signals from the structured JSON logs.
resource "aws_cloudwatch_log_metric_filter" "llm_errors" {
  name           = "${var.project}-llm-errors"
  log_group_name = aws_cloudwatch_log_group.app.name
  pattern        = "{ $.event = \"turn.llm_error\" }"
  metric_transformation {
    name          = "LLMTurnErrors"
    namespace     = var.project
    value         = "1"
    default_value = "0"
  }
}

resource "aws_cloudwatch_log_metric_filter" "errors" {
  name           = "${var.project}-error-logs"
  log_group_name = aws_cloudwatch_log_group.app.name
  pattern        = "{ $.level = \"error\" }"
  metric_transformation {
    name          = "ErrorLogs"
    namespace     = var.project
    value         = "1"
    default_value = "0"
  }
}

resource "aws_cloudwatch_metric_alarm" "llm_errors" {
  alarm_name          = "${var.project}-llm-turn-errors"
  alarm_description   = "Turns ending in an LLM error (all retries + fallback exhausted)"
  namespace           = var.project
  metric_name         = "LLMTurnErrors"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 5
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# External uptime check: Route 53 health check on /healthz over HTTPS (works with sslip.io).
resource "aws_route53_health_check" "https" {
  fqdn              = local.domain
  port              = 443
  type              = "HTTPS"
  resource_path     = "/healthz"
  failure_threshold = 3
  request_interval  = 30
  tags              = { Name = "${var.project}-https" }
}

# Route 53 health-check metrics are published only in us-east-1, so the alarm (and the SNS
# topic it notifies) can only live there; in other regions the health check still shows
# status in the console.
resource "aws_cloudwatch_metric_alarm" "uptime" {
  count               = var.region == "us-east-1" ? 1 : 0
  alarm_name          = "${var.project}-https-down"
  alarm_description   = "Public /healthz failing from Route 53 checkers"
  namespace           = "AWS/Route53"
  metric_name         = "HealthCheckStatus"
  dimensions          = { HealthCheckId = aws_route53_health_check.https.id }
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# Spend guard. Measured BEFORE credits (include_credit = false), so it still warns while
# Free-plan / promotional credits are absorbing the bill.
resource "aws_budgets_budget" "monthly" {
  count        = var.alert_email != "" ? 1 : 0
  name         = "${var.project}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_types {
    include_credit = false
    include_refund = false
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}
