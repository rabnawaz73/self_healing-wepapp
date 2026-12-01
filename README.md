# CloudRescue

CloudRescue is a FastAPI demo deployed to AWS Lambda as a container image. GitHub
Actions tests and publishes each image, blocks deployment when ECR reports critical
or high vulnerabilities, applies the application Terraform configuration, and checks
the `live` Lambda alias through readiness, version, and catalog endpoints. Deployment
rollback is automatic when those checks fail. A separate, not-yet-applied Terraform
root defines continuous monitoring, conservative release rollback, and DSQL backups;
these resources are not active in AWS until reviewed, costed, and explicitly applied.

## Technology

- Python and FastAPI
- Docker
- AWS Lambda container image and Function URL
- Amazon ECR
- Terraform
- GitHub Actions
- GitHub OIDC
- AWS CloudWatch

The Lambda Function URL is configured for unauthenticated public access. Anyone
with the URL can invoke it; it has no built-in rate limiting or web application
firewall.

## Aurora DSQL setup

The application uses the official Aurora DSQL Python connector with IAM
authentication and a scoped `cloudrescue_app` database role. The production
cluster is managed by a separate Terraform root at `terraform/dsql`; it is not
applied by the ordinary application deployment workflow. That root uses its own
remote state key, enables deletion protection, and prevents accidental Terraform
destruction. CI validates it but never applies it.

After the Terraform state backend is ready and production cluster creation is
approved, use a non-root IAM identity with access to this Terraform state and
provision the cluster separately. Applying this root creates a billable
production resource:

```powershell
terraform -chdir=terraform/dsql init
terraform -chdir=terraform/dsql plan
terraform -chdir=terraform/dsql apply
terraform -chdir=terraform/dsql output -raw dsql_cluster_arn
terraform -chdir=terraform/dsql output -raw dsql_cluster_identifier
```

The AWS provider does not export the connection endpoint, so retrieve it from
the DSQL API using the output identifier:

```powershell
$clusterId = terraform -chdir=terraform/dsql output -raw dsql_cluster_identifier
$dsqlEndpoint = aws dsql get-cluster --region us-east-1 --identifier $clusterId --query endpoint --output text
```

Supply that endpoint and the cluster ARN to the application Terraform root and
GitHub repository variables. Until the cluster, schema, catalog, and role
mapping are configured, `/health` is unhealthy and deployment health checks
will not promote the release. The GitHub deployment job is skipped until the
DSQL endpoint and cluster ARN repository variables are configured.

For an already-approved cluster, connect with an administrative identity that
has `dsql:DbConnectAdmin` and run each statement in `database/schema.sql` and
`database/seed.sql` separately. Then create and map the application role (replace
`<account-id>` with the AWS account that owns the Lambda role):

```sql
CREATE ROLE cloudrescue_app WITH LOGIN;
AWS IAM GRANT cloudrescue_app TO 'arn:aws:iam::<account-id>:role/cloudrescue-lambda-execution';
GRANT SELECT ON public.products TO cloudrescue_app;
GRANT USAGE ON SCHEMA cloudrescue_private TO cloudrescue_app;
GRANT SELECT, INSERT, UPDATE ON cloudrescue_private.orders TO cloudrescue_app;
GRANT SELECT, INSERT ON cloudrescue_private.order_items TO cloudrescue_app;
```

Seed the catalog as `admin` before switching to the scoped application role; the
app role only needs read access to products. Customer names and order records are
kept in the separate `cloudrescue_private` schema. The application role receives
`dsql:DbConnect` only for the exact cluster ARN supplied to Terraform.

After configuring the cluster values, run Terraform once with an administrative
AWS identity so the Lambda execution role receives `dsql:DbConnect` for that
cluster. The GitHub deployment role is intentionally not allowed to change IAM
permissions.

Configure these GitHub repository values before deploying the database-backed
storefront:

- Variables `DSQL_ENDPOINT` and `DSQL_CLUSTER_ARN` for the approved cluster.
- Secret `ADMIN_API_TOKEN` with a random value of at least 32 characters. This
  token is stored in Terraform state as a Lambda environment variable; keep the
  state bucket private and encrypted.

Admin requests use `Authorization: Bearer <ADMIN_API_TOKEN>`. List orders with
`GET /admin/orders?limit=50` and update a status with
`PATCH /admin/orders/{order_id}/status`, sending one of `created`, `processing`,
`shipped`, `completed`, or `cancelled`.

The storefront reads its catalog from Aurora DSQL, supports a multi-item cart,
and persists orders. The bearer-token-protected admin API lists orders and
updates their status. Customer sign-in, payments, and catalog editing are not
implemented. The included seed file contains the existing three sample
CloudRescue products; no real product images or merchandise data were supplied.

`/health/live` reports whether the application handler is responding without
checking dependencies. `/health/ready` checks the required DSQL tables and
returns only a generic unhealthy status if the check fails. `/health` remains a
compatibility alias for readiness. The continuous monitoring configuration is
in `terraform/monitoring`; it is separate from application deployment and is
not deployed. Its five-minute canary checks liveness, readiness, version, and
a non-empty catalog, and the alarms notify an SNS email subscription.

The recovery controller only rolls back when an alarm remains active, the
candidate release is under 60 minutes old, the alias has a valid last-known-good
marker, the candidate fails read-only probes, and the marked baseline passes
those same probes. If both versions fail (for example, during a shared DSQL
outage), it notifies but does not roll back. Deployment scripts mark a version
known-good only after the external smoke check succeeds. A missing marker disables
automatic rollback. The controller checks GET endpoints only; it does not place
synthetic orders or verify writes.

The separate monitoring root also defines Aurora DSQL backups twice daily with
35-day retention, targeting only the configured cluster ARN. This cadence is
intended to support the selected 24-hour RPO, but no restore test has been run;
the selected 4-hour RTO is therefore unverified. DSQL restore creates a new
cluster, so restoration still requires a documented cutover procedure and
database/application connectivity checks.

At the AWS Price List rate of $0.0012 per canary run in us-east-1, a five-minute
schedule is about $10.37/month before any free-tier allowance. S3 artifacts,
CloudWatch logs/metrics, SNS, Lambda recovery invocations, and especially DSQL
backup storage add costs. AWS Price List lists DSQL warm backup storage at
$0.10/GB-month; 70 retained full recovery points (35 days at twice daily) could
therefore be about $7 per GB of source data per month at steady state, subject
to actual backup storage behavior. The actual cluster storage and resulting
bill are not known, so this is not a complete cost quote.
Do not apply
`terraform/monitoring` until that estimate and the plan have been reviewed and
approved. The email subscription also requires the recipient to confirm SNS.

## Project structure

```text
app/                    FastAPI application
database/               Aurora DSQL schema and initial catalog data
tests/                  Automated application tests
docker/                 Container image definition
recovery/               Read-only diagnosis and guarded Lambda rollback controller
terraform/              Application and separately managed monitoring infrastructure
scripts/                Deployment, health-check, rollback, scan and state scripts
.github/workflows/      CI/CD workflows
```

## Local application setup

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
```

## AWS deployment setup

The deployment uses account `888583764374` in `us-east-1`. Before enabling the
workflow, run `aws login` for that account and inspect
`scripts/bootstrap_terraform_state.sh`. Only run it when you are ready to create
the state bucket and migrate Terraform state: it migrates all local workspaces,
including any unrelated or previous-account state still present locally. The
bucket is private, encrypted, and versioned; S3 storage and versioning may incur
charges. The script refuses to run in a different AWS account.

After migration, run Terraform once with an administrative AWS identity so it can
update the GitHub Actions role permissions for the backend and alias deployment.
Use the existing image URI from ECR for `image_uri`; do not run Terraform from the
`default` workspace, which contains state for the previous account:

```bash
eval "$(aws configure export-credentials --format env)"
REPOSITORY_URI="$(terraform -chdir=terraform output -raw ecr_repository_url)"
IMAGE_TAG="$(aws ecr describe-images --repository-name cloudrescue \
  --region us-east-1 \
  --query 'sort_by(imageDetails, &imagePushedAt)[-1].imageTags[0]' --output text)"
terraform -chdir=terraform apply -auto-approve \
  -var="image_uri=$REPOSITORY_URI:$IMAGE_TAG" \
  -var="app_version=bootstrap"
```

Then configure:

- GitHub Actions secret `AWS_DEPLOY_ROLE_ARN` with the Terraform output
  `github_actions_role_arn` (`terraform -chdir=terraform output -raw github_actions_role_arn`).
- GitHub Actions repository variable `AWS_REGION` with `us-east-1`.
- For the DSQL-backed app, also configure `DSQL_ENDPOINT`, `DSQL_CLUSTER_ARN`,
  and the `ADMIN_API_TOKEN` secret described above. The workflow never creates
  an Aurora DSQL cluster; that requires separate approval and provisioning.
- The new ECR scan gate requires `ecr:DescribeImageScanFindings` on the
  `cloudrescue` repository. The Terraform policy change is not active in AWS
  until an authorized IAM administrator applies it. Until then, deployment
  fails closed at the scan step.

The workflow selects the `cloudrescue-888583764374` workspace, publishes an
immutable Lambda version, points the `live` alias at it, and health-checks the
alias-qualified Function URL against the application commit SHA. On failure it
restores the alias to the previous numeric Lambda version and checks for that
version's `APP_VERSION`; these are separate identifiers.

The first migration from the current unqualified Function URL is a one-time public
URL change. The workflow retains the old URL and permission while creating the
alias-qualified URL and permission, checks the new alias URL, and only then removes
the old endpoint. The alias URL stays stable across later deployments because
deployments update the alias target rather than replacing the URL. After the
migration, retrieve the canonical URL with
`terraform -chdir=terraform output -raw function_url`. A completely new Lambda
function has no previous version to roll back to; an existing function without an
alias is first given a published rollback baseline.

## Monitoring and backup deployment

Monitoring is intentionally isolated at `terraform/monitoring`; the normal app
workflow never applies this root. After review and cost approval, set
`TF_VAR_function_url`, `TF_VAR_dsql_cluster_arn`, and `TF_VAR_notification_email`
without putting the notification address in source control, then initialize and
review the plan:

```powershell
terraform -chdir=terraform/monitoring init
terraform -chdir=terraform/monitoring plan
```

Applying it creates a public-endpoint canary, CloudWatch alarms, an SNS email
subscription, a guarded recovery Lambda, and an AWS Backup plan. Confirm the
subscription email in SNS. The twice-daily backup schedule is a design target
for the chosen RPO, not proof of a 24-hour RPO under missed/failed backup jobs.
No restore exercise or production cutover has been performed; the 4-hour RTO
remains unverified. Keep restore drills outside production unless separately
approved.

### Recovery lock and incident safeguards

The recovery controller uses the existing private, SSE-S3-encrypted canary
artifacts bucket, storing its lock and incident state at
`recovery-locks/controller-state.json`. Initial acquisition uses S3
`If-None-Match: *`; stale-lease takeover and state updates use `If-Match` with
the current ETag. Release verifies the unique owner token and conditionally
writes against the latest ETag, so an expired owner cannot release a newer
owner's lock. The recovery role is limited to `s3:GetObject` and
`s3:PutObject` on that single object. The lock prefix is not covered by the
canary-results lifecycle rule.

The lease lasts 420 seconds, exceeding the controller's 300-second Lambda
timeout. A crashed invocation can therefore delay the next recovery until the
lease expires; keep the Lambda timeout below the lease duration. The controller
stores idempotency records for alarm transitions for 30 days (up to 20,000
records), allows at most two attempts per alarm transition, and applies a 15-minute
global cooldown after a successful rollback. An already-running recovery causes
a graceful `busy` result.

This lock prevents concurrent recovery operations; it does not reserve Lambda
capacity or increase the regional concurrency quota. If the account quota is
exhausted, the recovery invocation can still be throttled before it acquires a
lock. At 30 recovery invocations per month, the expected two GET and five PUT
requests per processed incident cost approximately **$0.000774/month** using the
[Amazon S3 pricing](https://aws.amazon.com/s3/pricing/) request rates for
US East (N. Virginia); conditional requests use the same request rates
[documented by AWS](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-requests.html).
This estimate includes the failed create-if-absent check once the state object
exists. The single small state object adds negligible storage cost. These
figures exclude unusual contention/retries and existing bucket costs. For
operational visibility, consider CloudTrail S3 data events and S3 request
metrics for this key; neither is enabled by this change.
