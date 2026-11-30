resource "aws_ecr_repository" "app" {
  name                 = var.project_name
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Expire sha-tagged images beyond the five newest"
      selection = {
        tagStatus     = "tagged"
        countType     = "imageCountMoreThan"
        countNumber   = 5
        tagPrefixList = ["sha-"]
      }
      action = { type = "expire" }
    }]
  })
}

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${var.project_name}"
  retention_in_days = 30
}

resource "aws_lambda_function" "app" {
  count = var.image_uri == "" ? 0 : 1

  function_name = var.project_name
  role          = aws_iam_role.lambda_execution.arn
  package_type  = "Image"
  image_uri     = var.image_uri
  architectures = ["x86_64"]
  publish       = true
  timeout       = 30
  memory_size   = 512

  environment {
    variables = {
      APP_VERSION     = var.app_version
      ENVIRONMENT     = var.environment
      FORCE_UNHEALTHY = "false"
      DSQL_ENDPOINT   = var.dsql_endpoint
      DSQL_USER       = "cloudrescue_app"
      ADMIN_API_TOKEN = var.admin_api_token
    }
  }

  depends_on = [aws_cloudwatch_log_group.lambda]
}

resource "aws_lambda_alias" "live" {
  count = var.image_uri == "" ? 0 : 1

  name             = var.lambda_alias
  function_name    = aws_lambda_function.app[0].function_name
  function_version = var.lambda_version_override == "" ? aws_lambda_function.app[0].version : var.lambda_version_override
  description      = "Healthy production version"
}

moved {
  from = aws_lambda_function_url.app[0]
  to   = aws_lambda_function_url.legacy[0]
}

moved {
  from = aws_lambda_permission.function_url_invoke[0]
  to   = aws_lambda_permission.function_url_invoke_legacy[0]
}

resource "aws_lambda_function_url" "live" {
  count = var.image_uri == "" ? 0 : 1

  function_name      = aws_lambda_function.app[0].function_name
  qualifier          = aws_lambda_alias.live[0].name
  authorization_type = "NONE"

  lifecycle {
    create_before_destroy = true
  }

  cors {
    allow_origins = ["*"]
    allow_methods = ["GET", "POST", "PATCH"]
    allow_headers = ["content-type", "authorization"]
  }
}

resource "aws_lambda_permission" "function_url_invoke_live" {
  count = var.image_uri == "" ? 0 : 1

  statement_id             = "FunctionURLInvokeAllowPublicAccessLive"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.app[0].function_name
  qualifier                = aws_lambda_alias.live[0].name
  principal                = "*"
  invoked_via_function_url = true
  depends_on               = [aws_lambda_function_url.live]

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_lambda_function_url" "legacy" {
  count = var.image_uri != "" && var.preserve_legacy_function_url ? 1 : 0

  function_name      = aws_lambda_function.app[0].function_name
  authorization_type = "NONE"

  cors {
    allow_origins = ["*"]
    allow_methods = ["GET", "POST"]
    allow_headers = ["content-type"]
  }

  depends_on = [
    aws_lambda_function_url.live,
    aws_lambda_permission.function_url_invoke_live
  ]
}

resource "aws_lambda_permission" "function_url_invoke_legacy" {
  count = var.image_uri != "" && var.preserve_legacy_function_url ? 1 : 0

  statement_id             = "FunctionURLInvokeAllowPublicAccess"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.app[0].function_name
  principal                = "*"
  invoked_via_function_url = true
  depends_on = [
    aws_lambda_function_url.legacy,
    aws_lambda_function_url.live,
    aws_lambda_permission.function_url_invoke_live
  ]
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "lambda_function_name" {
  value = var.image_uri == "" ? null : aws_lambda_function.app[0].function_name
}

output "lambda_alias" {
  value = var.image_uri == "" ? null : aws_lambda_alias.live[0].name
}

output "function_url" {
  value = var.image_uri == "" ? null : aws_lambda_function_url.live[0].function_url
}
