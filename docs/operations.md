# CloudRescue operations guide

This guide covers local development, the CI workflow, AWS prerequisites,
database provisioning, app deployment, and the optional monitoring and recovery
stack. Review every Terraform plan before applying it. Terraform configuration
is not evidence that the described resources currently exist.

## Local development and tests

### Requirements

- Python 3.12
- Docker only when building or running the container
- Terraform and AWS CLI only for infrastructure operations

### Setup

From the repository root in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
```

Run tests:

```powershell
python -m pytest -v
```

The test fixtures override the application store with an in-memory implementation.
Tests do not connect to AWS or Aurora DSQL. The GitHub workflow also checks the
Bash deployment scripts with `bash -n` and builds the Lambda container.

To run the app locally against a configured DSQL cluster:

```powershell
$env:DSQL_ENDPOINT = "<cluster-endpoint>"
$env:DSQL_USER = "cloudrescue_app"
$env:ADMIN_API_TOKEN = "<long-random-token>"
$env:APP_VERSION = "local"
$env:ENVIRONMENT = "development"
uvicorn app.main:app --reload
```

The AWS identity used by the local process must have permission to connect to
the DSQL cluster, and the DSQL database role must be mapped and granted the
application privileges. Do not use production credentials or real customer data
for local development.

## GitHub Actions CI/CD

The workflow is `.github/workflows/deploy.yml`. It triggers on pushes to `main`,
pull requests, and manual dispatch.

### Jobs

| Job | When it runs | What it does |
|---|---|---|
| **Test and build container** | All workflow events | Installs Python development dependencies, runs pytest, checks shell syntax, and builds a local validation image without publishing it. |
| **Validate Terraform** | All workflow events | Initializes and validates `terraform/`, `terraform/dsql/`, and `terraform/monitoring/`; checks Terraform formatting recursively in the app root. It does not apply the DSQL or monitoring roots. |
| **Build, push, and deploy** | Only a push to `main` and only when `DSQL_ENDPOINT` and `DSQL_CLUSTER_ARN` repository variables are non-empty | Requires the admin token, obtains AWS credentials through OIDC, pushes an immutable image, gates on ECR scan findings, applies app Terraform, and checks/marks the release. |

There are no path filters: a docs-only change pushed to `main` can take the same
deployment path as an app change when deployment variables are configured.
Pull requests, pushes to other branches, and manual dispatch do not satisfy the
deployment job's push-to-`main` condition. When DSQL variables are missing, the
deployment job is skipped; CI validation still runs.

### App-only and UI changes

The storefront UI is packaged in the app container. For an eligible push to
`main`, Actions rebuilds and scans a new image and runs Terraform. Terraform
compares the app root's desired configuration with its state and applies
required differences; it does not recreate unchanged resources just because a
workflow ran. An app-only release generally updates the Lambda image, publishes
a new Lambda version, and moves the `live` alias after the checks pass.

Changes to `terraform/dsql/` or `terraform/monitoring/` are validated by CI, but
the workflow does not apply those roots. They require a separate operator-driven
plan and apply.

## AWS and GitHub prerequisites

The repository's configured deployment targets are AWS account `888583764374`
and region `us-east-1`. Before deployment, verify the intended AWS identity and
the Terraform backend configuration. The state bootstrap script refuses to run
in a different AWS account.

Configure these GitHub repository values:

| Type | Name | Purpose |
|---|---|---|
| Secret | `AWS_DEPLOY_ROLE_ARN` | IAM role assumed by GitHub Actions through OIDC. |
| Variable | `AWS_REGION` | AWS deployment region, normally `us-east-1`. |
| Variable | `DSQL_ENDPOINT` | Approved DSQL cluster hostname. |
| Variable | `DSQL_CLUSTER_ARN` | Exact approved cluster ARN used for Lambda IAM permissions. |
| Secret | `ADMIN_API_TOKEN` | Random bearer token of at least 32 characters. |

`ADMIN_API_TOKEN` is passed to Terraform and stored as a Lambda environment
variable, which also means it is represented in Terraform state. Protect the
state bucket and limit access to the state and deployment secrets.

The GitHub OIDC trust policy is restricted to the configured repository identity
and branch. The deployment role needs the permissions defined in
`terraform/iam.tf`, including ECR scan-read access. IAM changes are not effective
until an authorized AWS administrator applies the Terraform change. The
deployment role is intentionally not allowed to grant itself new IAM
permissions.

## Terraform state bootstrap

`scripts/bootstrap_terraform_state.sh` creates or configures the S3 backend
bucket with public access blocked, bucket-owner-enforced ownership, versioning,
server-side encryption, and a transport-security policy. It then selects the
account-specific workspace and migrates Terraform state.

**Review this script and the local Terraform workspaces before running it.**
Terraform's `init -migrate-state` can migrate all local workspaces, including
unrelated or previous-account state present in the local Terraform data
directory. The bucket and versioning have storage costs.

Run only after authenticating to the intended account:

```bash
aws login
bash scripts/bootstrap_terraform_state.sh
```

After state is migrated, use the `cloudrescue-888583764374` workspace, not the
`default` workspace. The repository README's bootstrap procedure applies the
app root with an existing ECR image so Terraform can establish the resources and
GitHub role. Review the current state and plan first; do not copy an old image
tag or blindly apply with `-auto-approve`.

For example, once an image exists in ECR and the correct workspace/backend are
selected:

```bash
eval "$(aws configure export-credentials --format env)"
REPOSITORY_URI="$(terraform -chdir=terraform output -raw ecr_repository_url)"
IMAGE_TAG="$(aws ecr describe-images --repository-name cloudrescue \
  --region us-east-1 \
  --query 'sort_by(imageDetails, &imagePushedAt)[-1].imageTags[0]' --output text)"
terraform -chdir=terraform plan \
  -var="image_uri=$REPOSITORY_URI:$IMAGE_TAG" \
  -var="app_version=bootstrap"
```

Inspect the plan and apply only when the target account, workspace, resource
changes, and costs are understood. Retrieve the deployment role output with:

```powershell
terraform -chdir=terraform output -raw github_actions_role_arn
```

## Provisioning Aurora DSQL

The production cluster is a separate, billable resource. The ordinary app
workflow does not create it. The `terraform/dsql/` root uses a separate state
key, deletion protection, Terraform `prevent_destroy`, and an expected-account
check.

Only proceed with explicit approval and an administrative identity that is
authorized for the cluster and state:

```powershell
terraform -chdir=terraform/dsql init
terraform -chdir=terraform/dsql plan
```

Review the plan before applying. After cluster creation:

```powershell
terraform -chdir=terraform/dsql output -raw dsql_cluster_arn
$clusterId = terraform -chdir=terraform/dsql output -raw dsql_cluster_identifier
$dsqlEndpoint = aws dsql get-cluster --region us-east-1 --identifier $clusterId --query endpoint --output text
```

The AWS provider output includes the cluster ARN and identifier, but not the
connection endpoint; retrieve the endpoint through the DSQL API as shown.

### Initialize schema and role

For an approved cluster, connect with an administrative identity permitted to
connect to DSQL (`dsql:DbConnectAdmin`). Run the statements in
`database/schema.sql`, then seed the catalog with `database/seed.sql`. Create
and grant the scoped app role, replacing `<account-id>` with the owning AWS
account:

```sql
CREATE ROLE cloudrescue_app WITH LOGIN;
AWS IAM GRANT cloudrescue_app TO 'arn:aws:iam::<account-id>:role/cloudrescue-lambda-execution';
GRANT SELECT ON public.products TO cloudrescue_app;
GRANT USAGE ON SCHEMA cloudrescue_private TO cloudrescue_app;
GRANT SELECT, INSERT, UPDATE ON cloudrescue_private.orders TO cloudrescue_app;
GRANT SELECT, INSERT ON cloudrescue_private.order_items TO cloudrescue_app;
```

Seed as an administrative user before switching to the application role. The app
role needs read-only catalog access; customer and order data are stored under
`cloudrescue_private`.

Set GitHub repository variables `DSQL_ENDPOINT` and `DSQL_CLUSTER_ARN`, and set
the `ADMIN_API_TOKEN` secret. Apply the app Terraform root with an authorized
administrator so the Lambda execution role receives `dsql:DbConnect` scoped to
the exact cluster ARN. The GitHub deployment role cannot make this IAM change.
Until the database, schema, catalog, role mapping, grants, and app configuration
are ready, readiness fails and deployment smoke checks will not promote a
release.

## Application deployment and rollback

On an eligible push, `deploy.yml`:

1. Requires the admin token and configures temporary AWS credentials using the
   GitHub OIDC role.
2. Builds and pushes the image to ECR with a unique SHA/run-based immutable tag.
3. Waits for ECR scan results. A high or critical finding blocks deployment.
4. Runs `scripts/deploy.sh`, which initializes Terraform in the
   `cloudrescue-888583764374` workspace, records the previous numeric Lambda
   version and application version, and applies the app root.
5. Checks the alias-qualified Function URL with `scripts/health_check.py`.
   Readiness, expected `APP_VERSION`, a valid version endpoint, and a non-empty
   well-formed catalog must pass.
6. Marks the new Lambda version as known-good only after those checks succeed.

If deployment health checks fail and a prior numeric version was captured,
`scripts/deploy.sh` invokes `scripts/rollback.sh`. The rollback pins the alias to
that previous version, checks its prior application version, and updates the
known-good marker only after verification. A first deployment has no prior
release to restore.

The initial move from an unqualified Function URL to the alias URL is handled
with a temporary legacy endpoint: Terraform creates and validates the alias URL
before the old URL is removed. Later releases update the alias target without
changing the stable alias URL. The Function URL is public during this process.

The external health check makes GET requests only. It does not create an order or
prove that a database write succeeds.

## Optional monitoring, recovery, and backups

The `terraform/monitoring/` root is independent from app deployment and is not
applied by the GitHub workflow. Applying it can create billable resources. Review
its plan, permissions, and cost first. Supply the existing app Function URL,
approved DSQL cluster ARN, and an email address through environment variables;
avoid committing the email to source control:

```powershell
$env:TF_VAR_function_url = "<alias-function-url>"
$env:TF_VAR_dsql_cluster_arn = "<approved-cluster-arn>"
$env:TF_VAR_notification_email = "<operations-email>"
terraform -chdir=terraform/monitoring init
terraform -chdir=terraform/monitoring plan
```

Only apply after plan approval. Confirm the SNS email subscription after apply.
The monitoring root defines:

- A five-minute Synthetics canary checking liveness, readiness, production
  version metadata, and a non-empty catalog.
- CloudWatch alarms for two consecutive failed canary periods and Lambda
  Function URL 5xx metrics.
- SNS email notifications.
- A recovery Lambda with least-purpose access to the alias, version probes,
  alarms, notifications, and one S3 state object.
- An AWS Backup plan for the configured DSQL cluster, twice daily with 35-day
  retention.

### Recovery decision safeguards

The recovery Lambda considers only configured CloudWatch alarm state-change
events that are currently in `ALARM`. It checks the release age and the alias's
known-good marker, then invokes read-only GET probes on both the candidate and
baseline versions. It updates the alias only when the candidate fails and the
known-good baseline passes. It will not roll back if the marker is missing or
invalid, the candidate is too old, the candidate passes, or the baseline fails.
An active shared outage should therefore result in notification rather than an
unhelpful rollback.

S3 conditional writes and ETag compare-and-swap protect a 420-second lease. The
recovery Lambda timeout is 300 seconds. Incident records are retained for 30
days up to 20,000 records, with at most two attempts per alarm transition and a
15-minute cooldown after a successful rollback. A concurrent invocation returns
a `busy` result. These controls do not reserve Lambda concurrency; regional
concurrency exhaustion can still prevent an invocation.

### Backup and restore limitations

Twice-daily backups are intended to support a 24-hour recovery-point objective,
but missed or failed backups can violate it. No restore test is documented as
completed, so the 4-hour recovery-time objective is unverified. DSQL restore
creates a new cluster; recovery therefore needs a separately documented
cutover, IAM, schema/data, and app connectivity procedure. Do not perform a
production restore drill without separate approval.

The source README estimated five-minute canary charges at approximately
$10.37/month using a cited us-east-1 per-run rate, before free-tier allowance.
Actual costs also depend on S3 artifacts, CloudWatch usage, SNS, Lambda
invocations, DSQL backup storage, and cluster data. Treat that figure as an
estimate, not a quote.

## Operational checks

### App endpoint checks

The deployment script runs `scripts/health_check.py` against the Function URL.
For manual read-only checks, use:

```text
GET /health/live
GET /health/ready
GET /version
GET /products
```

`/health` is an alias for readiness. A 503 from readiness indicates the DSQL
configuration, connection, or required tables are unavailable, or the admin
token is not configured. `/products` should return a non-empty list and matching
count for the deployment health check to pass.

### Common failure points

| Symptom | Likely area to inspect |
|---|---|
| Deployment job skipped | Push event/branch and non-empty `DSQL_ENDPOINT` and `DSQL_CLUSTER_ARN` repository variables. |
| OIDC assume-role fails | `AWS_DEPLOY_ROLE_ARN`, `AWS_REGION`, repository/branch OIDC trust subject, and role permissions. |
| ECR scan step fails or waits out | Image scan status and `ecr:DescribeImageScanFindings` permission. Unknown/error scan states fail closed. |
| Terraform backend access fails | Correct AWS account, S3 state bucket/key permissions, workspace, and lockfile permissions. |
| Readiness returns 503 | DSQL endpoint, cluster connectivity, IAM database role mapping, schema/table setup, and `ADMIN_API_TOKEN`. |
| Catalog endpoint is empty | Seed data and `is_active` catalog rows. |
| Deployment health check fails | Compare `/health/ready`, `/version`, and `/products`; review Lambda logs and deployment output. |
| Recovery does not roll back | Alarm still active, release age, alias known-good marker, candidate/baseline probe results, incident retry/cooldown records, lock, and Lambda concurrency. |

Do not treat a failed readiness check caused by a shared database outage as
evidence that a new application release is defective.
