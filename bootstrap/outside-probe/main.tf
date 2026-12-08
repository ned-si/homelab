# ---------------------------------------------------------------------------
# The outside probe: every 5 minutes EventBridge Scheduler invokes a Lambda
# function that probes the public names from the internet and pings the
# healthchecks.io check homelab-outside with the round's state
# (docs/observability.md, Outside probe). Both roles are bound by the
# boundary homelab-outside-probe-boundary of bootstrap/github-oidc: write
# this log group, invoke this function, nothing else.
#
# Applied by the tofu workflow from main; plans that delete or replace are
# applied by hand (scripts/tofu.sh), as for bootstrap/aws-backup.
# ---------------------------------------------------------------------------

data "aws_caller_identity" "current" {}

locals {
  name         = "homelab-outside-probe"
  account_id   = data.aws_caller_identity.current.account_id
  boundary_arn = "arn:aws:iam::${local.account_id}:policy/${local.name}-boundary"
}

data "archive_file" "probe" {
  type             = "zip"
  output_path      = "${path.module}/.terraform/outside-probe.zip"
  output_file_mode = "0644"

  source {
    filename = "outside_probe.py"
    content  = file("${path.module}/lambda/outside_probe.py")
  }
  source {
    filename = "targets.json"
    content  = file("${path.module}/lambda/targets.json")
  }
}

resource "aws_cloudwatch_log_group" "probe" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = 14
}

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "lambda" {
  name                 = "${local.name}-lambda"
  description          = "The outside probe function: its own log group only"
  assume_role_policy   = data.aws_iam_policy_document.lambda_trust.json
  permissions_boundary = local.boundary_arn
}

data "aws_iam_policy_document" "lambda" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.probe.arn}:*"]
  }
}

resource "aws_iam_role_policy" "lambda" {
  name   = "logs"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}

# No reserved concurrency: a round ends within 60 s and the schedule fires
# every 300 s; reserving one fails on an account whose limit is 10.
resource "aws_lambda_function" "probe" {
  function_name    = local.name
  description      = "Probes the homelab's public names from the internet"
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.14"
  architectures    = ["arm64"]
  handler          = "outside_probe.handler"
  filename         = data.archive_file.probe.output_path
  source_code_hash = data.archive_file.probe.output_base64sha256
  memory_size      = 128
  timeout          = 60

  environment {
    variables = {
      PING_URL = var.ping_url
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.probe.name
  }

  depends_on = [aws_iam_role_policy.lambda]
}

resource "aws_scheduler_schedule" "probe" {
  name                         = local.name
  group_name                   = "default"
  schedule_expression          = "cron(0/5 * * * ? *)"
  schedule_expression_timezone = "UTC"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.probe.arn
    role_arn = aws_iam_role.scheduler.arn
    # Not jsonencode: it escapes < and >, and Scheduler then leaves the
    # keyword unreplaced.
    input = "{\"scheduled\":\"<aws.scheduler.scheduled-time>\"}"

    # A late round is a wrong round.
    retry_policy {
      maximum_retry_attempts       = 0
      maximum_event_age_in_seconds = 60
    }
  }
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
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = ["arn:aws:scheduler:${var.region}:${local.account_id}:schedule-group/default"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name                 = "${local.name}-scheduler"
  description          = "The outside probe schedule: invoke the function only"
  assume_role_policy   = data.aws_iam_policy_document.scheduler_trust.json
  permissions_boundary = local.boundary_arn
}

data "aws_iam_policy_document" "scheduler" {
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.probe.arn]
  }
}

resource "aws_iam_role_policy" "scheduler" {
  name   = "invoke"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler.json
}
