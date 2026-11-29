# CloudRescue

CloudRescue is a FastAPI demo deployed to AWS Lambda as a container image. GitHub
Actions tests and publishes each image, applies the Terraform configuration, checks
the `live` Lambda alias through `/health`, and restores the previous alias version
when that check fails. This is a deployment-time health check, not continuous
monitoring or automatic recovery from failures that happen later.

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

## Project structure

```text
app/                    FastAPI application
database/               Aurora DSQL schema and initial catalog data
tests/                  Automated application tests
docker/                 Container image definition
terraform/              AWS infrastructure
scripts/                Deployment, health-check, rollback and state setup scripts
.github/workflows/      CI/CD workflows
```

## Local application setup

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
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
