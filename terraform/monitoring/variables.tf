variable "aws_region" {
  description = "AWS region containing the production application and DSQL cluster"
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Prefix used for monitoring and recovery resources"
  type        = string
  default     = "cloudrescue-production"
}

variable "app_function_name" {
  description = "Existing Lambda application function name"
  type        = string
  default     = "cloudrescue"
}

variable "lambda_alias" {
  description = "Alias serving the production Function URL"
  type        = string
  default     = "live"
}

variable "function_url" {
  description = "Existing public alias Function URL used by the synthetic monitor"
  type        = string

  validation {
    condition     = can(regex("^https://[A-Za-z0-9.-]+\\.lambda-url\\.[A-Za-z0-9-]+\\.on\\.aws/$", var.function_url))
    error_message = "function_url must be the HTTPS AWS Lambda Function URL, including its trailing slash."
  }
}

variable "dsql_cluster_arn" {
  description = "Exact existing Aurora DSQL cluster ARN protected by the backup plan"
  type        = string

  validation {
    condition     = can(regex("^arn:[^:]+:dsql:[^:]+:[0-9]{12}:cluster/[A-Za-z0-9-]+$", var.dsql_cluster_arn))
    error_message = "dsql_cluster_arn must identify one Aurora DSQL cluster."
  }
}

variable "notification_email" {
  description = "Incident notification address; Terraform state stores this value"
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$", var.notification_email))
    error_message = "notification_email must be a valid email address."
  }
}
