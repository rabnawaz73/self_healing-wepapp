variable "aws_region" {
  description = "AWS region for the production Aurora DSQL cluster"
  type        = string
  default     = "us-east-1"
}

variable "expected_account_id" {
  description = "AWS account permitted to own the production cluster"
  type        = string
  default     = "888583764374"

  validation {
    condition     = can(regex("^[0-9]{12}$", var.expected_account_id))
    error_message = "expected_account_id must be a 12-digit AWS account ID."
  }
}
