variable "aws_region" {
  description = "AWS region where CloudRescue is deployed"
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Resource name prefix"
  type        = string
  default     = "cloudrescue"
}

variable "environment" {
  description = "Deployment environment"
  type        = string
  default     = "production"
}

variable "image_uri" {
  description = "Immutable ECR image URI for the Lambda container"
  type        = string
  default     = ""
}

variable "app_version" {
  description = "Application version stored in the container"
  type        = string
  default     = "1.0"
}

variable "lambda_alias" {
  description = "Stable Lambda alias used by the public Function URL"
  type        = string
  default     = "live"
}

variable "lambda_version_override" {
  description = "Numeric published Lambda version to pin the alias to during rollback"
  type        = string
  default     = ""

  validation {
    condition     = var.lambda_version_override == "" || can(regex("^[1-9][0-9]*$", var.lambda_version_override))
    error_message = "lambda_version_override must be empty or a numeric published Lambda version."
  }
}

variable "preserve_legacy_function_url" {
  description = "Keep the former unqualified public Function URL until the alias URL passes health checks"
  type        = bool
  default     = false
}

variable "github_owner" {
  description = "GitHub account or organization allowed to assume the deployment role"
  type        = string
  default     = "rabnawaz73"
}

variable "github_owner_id" {
  description = "Immutable GitHub account ID used in the OIDC subject claim"
  type        = string
  default     = "155346797"
}

variable "github_repository" {
  description = "GitHub repository allowed to assume the deployment role"
  type        = string
  default     = "self_healing-wepapp"
}

variable "github_repository_id" {
  description = "Immutable GitHub repository ID used in the OIDC subject claim"
  type        = string
  default     = "1466208240"
}

variable "github_branch" {
  description = "GitHub branch allowed to assume the deployment role"
  type        = string
  default     = "main"
}

variable "dsql_endpoint" {
  description = "Aurora DSQL cluster endpoint; leave empty until a cluster is approved and configured"
  type        = string
  default     = ""

  validation {
    condition = (
      (var.dsql_endpoint == "" && var.dsql_cluster_arn == "" && var.admin_api_token == "") ||
      (var.dsql_endpoint != "" && var.dsql_cluster_arn != "" && var.admin_api_token != "")
    )
    error_message = "Configure the DSQL endpoint, cluster ARN, and admin API token together, or leave all three empty."
  }
}

variable "dsql_cluster_arn" {
  description = "Exact Aurora DSQL cluster ARN for the Lambda dsql:DbConnect permission"
  type        = string
  default     = ""
}

variable "admin_api_token" {
  description = "Bearer token for the order-management API; stored in Terraform state"
  type        = string
  sensitive   = true
  default     = ""

  validation {
    condition     = var.admin_api_token == "" || length(var.admin_api_token) >= 32
    error_message = "admin_api_token must be at least 32 characters when configured."
  }
}
