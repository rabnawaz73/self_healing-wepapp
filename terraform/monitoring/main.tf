data "archive_file" "canary" {
  type        = "zip"
  output_path = "${path.module}/.terraform/cloudrescue-canary.zip"

  source {
    content  = templatefile("${path.module}/canary.js.tftpl", { function_url = var.function_url })
    filename = "index.js"
  }
}

data "archive_file" "recovery_controller" {
  type        = "zip"
  source_file = "${path.module}/../../recovery/controller.py"
  output_path = "${path.module}/.terraform/cloudrescue-recovery-controller.zip"
}

resource "aws_s3_bucket" "canary_artifacts" {
  bucket        = "cloudrescue-synthetics-${data.aws_caller_identity.current.account_id}-${var.aws_region}"
  force_destroy = false
}

resource "aws_s3_bucket_public_access_block" "canary_artifacts" {
  bucket                  = aws_s3_bucket.canary_artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "canary_artifacts" {
  bucket = aws_s3_bucket.canary_artifacts.id

  rule {
    blocked_encryption_types = ["SSE-C"]

    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "canary_artifacts" {
  bucket = aws_s3_bucket.canary_artifacts.id

  rule {
    id     = "expire-canary-artifacts"
    status = "Enabled"

    filter {
      prefix = "canary-results/"
    }

    expiration {
      days = 30
    }
  }
}

resource "aws_iam_role" "canary" {
  name = "${var.project_name}-canary"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "canary" {
  name = "${var.project_name}-canary"
  role = aws_iam_role.canary.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:GetObject"]
        Resource = "${aws_s3_bucket.canary_artifacts.arn}/canary-results/*"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetBucketLocation"]
        Resource = aws_s3_bucket.canary_artifacts.arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:CreateLogGroup"]
        Resource = "arn:${data.aws_partition.current.partition}:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/lambda/cwsyn-cloudrescue-production-*"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListAllMyBuckets", "xray:PutTraceSegments"]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["cloudwatch:PutMetricData"]
        Resource = "*"
        Condition = {
          StringEquals = { "cloudwatch:namespace" = "CloudWatchSynthetics" }
        }
      }
    ]
  })
}

resource "aws_synthetics_canary" "storefront" {
  name                     = "cloudrescue-production"
  artifact_s3_location     = "s3://${aws_s3_bucket.canary_artifacts.id}/canary-results/"
  execution_role_arn       = aws_iam_role.canary.arn
  handler                  = "index.handler"
  zip_file                 = data.archive_file.canary.output_path
  runtime_version          = "syn-nodejs-puppeteer-19.0"
  start_canary             = true
  success_retention_period = 30
  failure_retention_period = 30

  schedule {
    expression = "rate(5 minutes)"
  }

  run_config {
    timeout_in_seconds = 60
    memory_in_mb       = 960
  }

  depends_on = [
    aws_iam_role_policy.canary,
    aws_s3_bucket_lifecycle_configuration.canary_artifacts,
    aws_s3_bucket_public_access_block.canary_artifacts,
    aws_s3_bucket_server_side_encryption_configuration.canary_artifacts
  ]
}

resource "aws_sns_topic" "incidents" {
  name              = "${var.project_name}-incidents"
  kms_master_key_id = "alias/aws/sns"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.incidents.arn
  protocol  = "email"
  endpoint  = var.notification_email
}

data "aws_iam_policy_document" "sns_topic" {
  statement {
    sid       = "AllowCloudWatchAlarmNotifications"
    effect    = "Allow"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.incidents.arn]

    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values = [
        "arn:${data.aws_partition.current.partition}:cloudwatch:${var.aws_region}:${data.aws_caller_identity.current.account_id}:alarm:${var.project_name}-synthetics-failed",
        "arn:${data.aws_partition.current.partition}:cloudwatch:${var.aws_region}:${data.aws_caller_identity.current.account_id}:alarm:${var.project_name}-function-url-5xx"
      ]
    }
  }
}

resource "aws_sns_topic_policy" "incidents" {
  arn    = aws_sns_topic.incidents.arn
  policy = data.aws_iam_policy_document.sns_topic.json
}

resource "aws_iam_role" "recovery" {
  name = "${var.project_name}-recovery-controller"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "recovery" {
  name = "${var.project_name}-recovery-controller"
  role = aws_iam_role.recovery.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = [
          "arn:${data.aws_partition.current.partition}:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/lambda/${var.project_name}-recovery-controller:*",
          "arn:${data.aws_partition.current.partition}:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/lambda/${var.project_name}-recovery-controller"
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["lambda:GetAlias", "lambda:UpdateAlias"]
        Resource = "arn:${data.aws_partition.current.partition}:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${var.app_function_name}:${var.lambda_alias}"
      },
      {
        Effect   = "Allow"
        Action   = ["lambda:GetFunctionConfiguration", "lambda:InvokeFunction"]
        Resource = "arn:${data.aws_partition.current.partition}:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${var.app_function_name}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["cloudwatch:DescribeAlarms"]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["sns:Publish"]
        Resource = aws_sns_topic.incidents.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${aws_s3_bucket.canary_artifacts.arn}/recovery-locks/controller-state.json"
      }
    ]
  })
}

resource "aws_cloudwatch_log_group" "recovery" {
  name              = "/aws/lambda/${var.project_name}-recovery-controller"
  retention_in_days = 30
}

resource "aws_lambda_function" "recovery" {
  function_name    = "${var.project_name}-recovery-controller"
  role             = aws_iam_role.recovery.arn
  runtime          = "python3.12"
  handler          = "controller.handler"
  filename         = data.archive_file.recovery_controller.output_path
  source_code_hash = data.archive_file.recovery_controller.output_base64sha256
  memory_size      = 256
  timeout          = 300

  environment {
    variables = {
      ALARM_NAMES             = jsonencode(["${var.project_name}-synthetics-failed", "${var.project_name}-function-url-5xx"])
      FUNCTION_NAME           = var.app_function_name
      ALIAS_NAME              = var.lambda_alias
      ROLLBACK_WINDOW_MINUTES = "60"
      LOCK_BUCKET             = aws_s3_bucket.canary_artifacts.id
      LOCK_KEY                = "recovery-locks/controller-state.json"
      TOPIC_ARN               = aws_sns_topic.incidents.arn
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.recovery,
    aws_iam_role_policy.recovery
  ]
}

resource "aws_cloudwatch_metric_alarm" "synthetics_failed" {
  alarm_name          = "${var.project_name}-synthetics-failed"
  alarm_description   = "The five-minute CloudRescue storefront canary failed twice consecutively."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  metric_name         = "SuccessPercent"
  namespace           = "CloudWatchSynthetics"
  period              = 300
  statistic           = "Average"
  threshold           = 100
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.incidents.arn, aws_lambda_function.recovery.arn]
  ok_actions          = [aws_sns_topic.incidents.arn]

  dimensions = {
    CanaryName = aws_synthetics_canary.storefront.name
  }

  depends_on = [aws_sns_topic_policy.incidents]
}

resource "aws_cloudwatch_metric_alarm" "function_url_5xx" {
  alarm_name          = "${var.project_name}-function-url-5xx"
  alarm_description   = "The production Lambda Function URL returned 5xx responses in two consecutive periods."
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  metric_name         = "Url5xxCount"
  namespace           = "AWS/Lambda"
  period              = 300
  statistic           = "Sum"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.incidents.arn, aws_lambda_function.recovery.arn]
  ok_actions          = [aws_sns_topic.incidents.arn]

  dimensions = {
    FunctionName = var.app_function_name
    Resource     = "${var.app_function_name}:${var.lambda_alias}"
  }

  depends_on = [aws_sns_topic_policy.incidents]
}

resource "aws_lambda_permission" "alarm_invokes_recovery" {
  for_each = {
    canary       = aws_cloudwatch_metric_alarm.synthetics_failed.arn
    function_url = aws_cloudwatch_metric_alarm.function_url_5xx.arn
  }

  statement_id   = "AllowCloudWatchAlarm${each.key}"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.recovery.function_name
  principal      = "lambda.alarms.cloudwatch.amazonaws.com"
  source_account = data.aws_caller_identity.current.account_id
  source_arn     = each.value
}

resource "aws_iam_role" "backup" {
  name = "${var.project_name}-backup"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "backup.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "backup" {
  role       = aws_iam_role.backup.name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/service-role/AWSBackupServiceRolePolicyForBackup"
}

resource "aws_iam_role_policy_attachment" "restore" {
  role       = aws_iam_role.backup.name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/service-role/AWSBackupServiceRolePolicyForRestores"
}

resource "aws_backup_vault" "dsql" {
  name = "${var.project_name}-dsql"
}

resource "aws_backup_plan" "dsql" {
  name = "${var.project_name}-dsql-12-hour"

  rule {
    rule_name         = "dsql-twice-daily"
    target_vault_name = aws_backup_vault.dsql.name
    schedule          = "cron(0 0/12 * * ? *)"
    start_window      = 60
    completion_window = 240

    lifecycle {
      delete_after = 35
    }
  }
}

resource "aws_backup_selection" "dsql" {
  name         = "${var.project_name}-dsql-cluster"
  plan_id      = aws_backup_plan.dsql.id
  iam_role_arn = aws_iam_role.backup.arn
  resources    = [var.dsql_cluster_arn]
}
