output "canary_name" {
  value = aws_synthetics_canary.storefront.name
}

output "incident_topic_arn" {
  value = aws_sns_topic.incidents.arn
}

output "recovery_controller_name" {
  value = aws_lambda_function.recovery.function_name
}

output "dsql_backup_plan_id" {
  value = aws_backup_plan.dsql.id
}

output "dsql_backup_vault_name" {
  value = aws_backup_vault.dsql.name
}
