# CloudRescue

CloudRescue is a serverless storefront and deployment-resilience demonstration.
The application is a Python/FastAPI service packaged as a container and served by
AWS Lambda. It reads a product catalog and persists orders in Aurora DSQL. GitHub
Actions tests and packages changes, scans release images, and deploys application
releases through Terraform. A separate Terraform root describes optional
monitoring, guarded rollback, and database backups.

> **Deployment status:** This repository defines the infrastructure but does not
> prove which AWS resources are currently deployed. The application deployment,
> production DSQL cluster, and monitoring/backup stack have separate setup and
> approval requirements. The DSQL and monitoring Terraform roots are validated
> by CI but are not applied by the normal deployment workflow.

## At a glance

- **Storefront:** catalog browsing, browser-based multi-item cart, and order
  placement.
- **Order management:** bearer-token-protected endpoints to list orders and
  change their status.
- **Runtime:** Docker image on AWS Lambda, exposed through a public Lambda
  Function URL targeting the stable `live` alias.
- **Data:** Aurora DSQL, authenticated from Lambda using IAM and the Aurora DSQL
  Python connector.
- **Delivery:** GitHub Actions tests and builds changes, validates Terraform,
  scans deployment images in ECR, deploys to Lambda, and checks the live release.
- **Optional resilience:** CloudWatch Synthetics, CloudWatch alarms, SNS alerts,
  a guarded rollback controller, and AWS Backup. These require a separate,
  reviewed Terraform apply.

The Function URL is public and does not provide built-in rate limiting or a web
application firewall. Admin endpoints require a bearer token; customer sign-in,
payments, and catalog editing are not implemented.

## Documentation

- [Architecture and application reference](docs/architecture.md): components,
  request flow, API, AWS services, access boundaries, and limitations.
- [Operations and deployment guide](docs/operations.md): local development,
  CI behavior, AWS setup, database provisioning, deployment, monitoring, and
  recovery.

## Quick start: local development

Requires Python 3.12. From the repository root, create a virtual environment and
install development dependencies:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
```

Run the application tests:

```powershell
python -m pytest -v
```

The tests replace the database store with an in-memory implementation; they do
not require AWS credentials or a live DSQL cluster. To run the application
locally, configure an Aurora DSQL endpoint and a database role with the
permissions documented in the [operations guide](docs/operations.md), then run:

```powershell
uvicorn app.main:app --reload
```

## Repository map

| Path | Responsibility |
|---|---|
| `app/` | FastAPI app, configuration, HTTP routes, storefront, and DSQL persistence. |
| `database/` | DSQL schema and sample catalog seed statements. |
| `docker/` | Python Lambda container image definition. |
| `recovery/` | Alarm-driven, conservative Lambda alias rollback controller. |
| `scripts/` | CI scan checks, deployment and rollback, health checks, and Terraform state bootstrap. |
| `terraform/` | App deployment infrastructure and independent DSQL and monitoring roots. |
| `tests/` | API, store, recovery, health-check, and image-scan tests. |
| `.github/workflows/` | GitHub Actions CI/CD workflow. |

## Important operational notes

- Do not apply `terraform/monitoring` or create the production DSQL cluster
  without reviewing the Terraform plan, permissions, and expected costs.
- The admin token is injected as a Lambda environment variable and is present in
  Terraform state. Keep the state bucket private, encrypted, and access-controlled.
- Backups are a design, not proof of recoverability. No DSQL restore exercise or
  production cutover has been verified; the documented 24-hour RPO and 4-hour RTO
  are targets, not demonstrated guarantees.
- Read the [operations guide](docs/operations.md) before migrating Terraform
  state, applying infrastructure, or running recovery procedures.
