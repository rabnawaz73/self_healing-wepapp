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
  function_version = var.deployment_version == "" ? aws_lambda_function.app[0].version : var.deployment_version
  description      = "Healthy production version"
}

resource "aws_lambda_function_url" "app" {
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

resource "aws_lambda_permission" "function_url_invoke" {
  count = var.image_uri == "" ? 0 : 1

  statement_id             = "FunctionURLInvokeAllowPublicAccess"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.app[0].function_name
  qualifier                = aws_lambda_alias.live[0].name
  principal                = "*"
  invoked_via_function_url = true
  depends_on               = [aws_lambda_function_url.app]

  lifecycle {
    create_before_destroy = true
  }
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
  value = var.image_uri == "" ? null : aws_lambda_function_url.app[0].function_url
}
