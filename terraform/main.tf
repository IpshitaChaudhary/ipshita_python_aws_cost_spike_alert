terraform {
  required_version = ">= 1.5"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 5.0" }
    archive = { source = "hashicorp/archive", version = "~> 2.4" }
  }
}

variable "alert_emails" {
  type        = list(string)
  description = "Email addresses subscribed to the SNS topic"
}
variable "spike_ratio" {
  type    = number
  default = 1.5
}
variable "min_daily_rise" {
  type        = number
  default     = 2
  description = "Minimum USD/day above normal before alerting"
}
variable "schedule" {
  type    = string
  default = "rate(6 hours)"
}
variable "ignore_services" {
  type    = list(string)
  default = []
}
variable "account_names" {
  type        = map(string)
  default     = {}
  description = "Optional map of account id -> friendly name for the email"
}

data "archive_file" "lambda" {
  type        = "zip"
  source_file = "${path.module}/../src/handler.py"
  output_path = "${path.module}/build/handler.zip"
}

resource "aws_sns_topic" "alerts" {
  name = "cost-spike-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  for_each  = toset(var.alert_emails)
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = each.value
}

resource "aws_ssm_parameter" "state" {
  name  = "/cost-spike-alert/sent"
  type  = "String"
  value = "{}"
  lifecycle { ignore_changes = [value] }
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "perms" {
  statement {
    actions   = ["ce:GetCostAndUsage"]
    resources = ["*"] # Cost Explorer does not support resource-level permissions
  }
  statement {
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.alerts.arn]
  }
  statement {
    actions   = ["ssm:GetParameter", "ssm:PutParameter"]
    resources = [aws_ssm_parameter.state.arn]
  }
}

resource "aws_iam_role" "lambda" {
  name               = "cost-spike-alert"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

resource "aws_iam_role_policy" "perms" {
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.perms.json
}

resource "aws_iam_role_policy_attachment" "logs" {
  role       = aws_iam_role.lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_lambda_function" "this" {
  function_name    = "cost-spike-alert"
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.12"
  handler          = "handler.lambda_handler"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  timeout          = 60
  environment {
    variables = {
      TOPIC_ARN       = aws_sns_topic.alerts.arn
      STATE_PARAM     = aws_ssm_parameter.state.name
      SPIKE_RATIO     = tostring(var.spike_ratio)
      MIN_DAILY_RISE  = tostring(var.min_daily_rise)
      IGNORE_SERVICES = join(",", var.ignore_services)
      ACCOUNT_NAMES   = jsonencode(var.account_names)
    }
  }
}

resource "aws_cloudwatch_event_rule" "schedule" {
  name                = "cost-spike-alert-schedule"
  schedule_expression = var.schedule
}

resource "aws_cloudwatch_event_target" "lambda" {
  rule = aws_cloudwatch_event_rule.schedule.name
  arn  = aws_lambda_function.this.arn
}

resource "aws_lambda_permission" "events" {
  statement_id  = "AllowEventBridge"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.schedule.arn
}
