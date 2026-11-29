output "dsql_cluster_arn" {
  description = "Production Aurora DSQL cluster ARN for the application Terraform root"
  value       = aws_dsql_cluster.production.arn
}

output "dsql_cluster_identifier" {
  description = "Production Aurora DSQL cluster identifier"
  value       = aws_dsql_cluster.production.identifier
}
