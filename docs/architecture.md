# CloudRescue architecture

This document describes the application and AWS infrastructure represented by
the repository. Terraform configuration describes intended resources; it does
not, by itself, prove that a resource has been applied or is currently healthy.

## System overview

```mermaid
flowchart LR
    Visitor[Customer or admin] -->|HTTPS| URL[Public Lambda Function URL<br/>live alias]
    URL --> App[Lambda container<br/>FastAPI + Mangum]
    App -->|IAM-authenticated TLS| DB[Aurora DSQL]
    App --> Logs[CloudWatch Logs]

    Actions[GitHub Actions] -->|GitHub OIDC / STS| DeployRole[IAM deployment role]
    Actions -->|Push immutable image| ECR[Amazon ECR]
    Actions -->|Terraform apply| App

    Canary[CloudWatch Synthetics<br/>optional, every 5 minutes] --> URL
    Canary --> Alarms[CloudWatch alarms]
    Alarms --> SNS[Amazon SNS email]
    Alarms --> Recovery[Recovery Lambda]
    Recovery -->|Probe versions; update alias| App
    Recovery --> Lock[S3 conditional lock and incident state]
    Backup[AWS Backup plan<br/>optional] --> DB
```

The application Terraform root manages the app's ECR repository, IAM roles,
Lambda function, alias, Function URL, and application log group. The production
DSQL cluster and the optional monitoring, recovery, and backup resources live in
separate Terraform roots. The normal application workflow does not apply those
roots.

## Application

### Runtime and configuration

`app/main.py` creates the FastAPI application and wraps it with Mangum so Lambda
can invoke it. The container starts at `app.main.handler`. The main settings are
read in `app/config.py`:

| Setting | Purpose |
|---|---|
| `APP_VERSION` | Release identifier reported by health and version endpoints. |
| `ENVIRONMENT` | Environment label, normally `production`. |
| `FORCE_UNHEALTHY` | Optional switch that forces readiness to fail. |
| `DSQL_ENDPOINT` | Aurora DSQL hostname. |
| `DSQL_USER` | Database role, defaulting to `cloudrescue_app`. |
| `ADMIN_API_TOKEN` | Bearer token protecting admin order endpoints. |

The application uses a lazy, small DSQL connection pool. Connections use the
Aurora DSQL connector, IAM authentication, and TLS certificate verification.
Database errors are logged and exposed to callers as a generic unavailable
response rather than returning connection details.

### Request and order flow

The storefront HTML and JavaScript are served from `app/routes.py`. The browser
loads products from the API, maintains a cart in memory, and submits product IDs,
quantities, and a customer name. The API validates the input; the server loads
the active products and prices from DSQL, calculates totals, and writes the
order header and line items in one transaction. The browser does not supply
trusted prices.

The application exposes:

| Method and path | Behavior |
|---|---|
| `GET /` | Serves the storefront. |
| `GET /health/live` | Confirms the handler responds; does not check dependencies. |
| `GET /health/ready` | Checks required DSQL tables and reports generic readiness. |
| `GET /health` | Compatibility alias for readiness. |
| `GET /version` | Returns application version and environment. |
| `GET /products` | Returns active catalog items and a count. |
| `POST /orders` | Creates an order with either `product_id`/`quantity` or an `items` array. |
| `GET /admin/orders?limit=50` | Lists up to 100 recent orders; requires a bearer token. |
| `PATCH /admin/orders/{order_id}/status` | Updates an order status; requires a bearer token. |

Order item quantities are bounded, the combined quantity for a product cannot
exceed 100, and an order may contain at most 50 submitted items. Status values
are `created`, `processing`, `shipped`, `completed`, and `cancelled`. Invalid
requests receive FastAPI/Pydantic validation errors; unavailable database
operations return HTTP 503, and missing products or orders return HTTP 404.

Admin requests use:

```http
Authorization: Bearer <ADMIN_API_TOKEN>
```

The token is compared using a constant-time comparison. If it is not configured,
admin operations are unavailable and readiness fails.

### Database

`database/schema.sql` creates:

- `public.products`: catalog name, description, category, price, image URL, and
  active flag.
- `cloudrescue_private.orders`: customer name, status, total, and creation time.
- `cloudrescue_private.order_items`: product snapshot, quantity, unit price, and
  line total for each order item.

`database/seed.sql` inserts three demonstration products. Catalog editing and
automated schema migration are not implemented; schema and seed statements are
run manually during database setup.

The application IAM role receives `dsql:DbConnect` for the configured cluster.
The database role mapping and SQL grants are separate database setup steps. The
intended `cloudrescue_app` grants read access to products and the required order
read/write privileges in `cloudrescue_private`.

## AWS services

| Service | Purpose in this design |
|---|---|
| **AWS Lambda** | Runs the app container as a published function version. A `live` alias selects the production version. A second Lambda is defined for optional recovery. |
| **Lambda Function URL** | Provides the public HTTPS endpoint. It targets the `live` alias so the endpoint remains stable while releases change. Authorization type is `NONE`. |
| **Amazon ECR** | Stores immutable app images, scans on push, and applies a lifecycle rule retaining the five newest SHA-tagged images. |
| **Aurora DSQL** | Stores products and customer orders. The DSQL cluster is managed independently from app deployment. |
| **IAM and STS** | Limit runtime and automation permissions. Lambda obtains database connectivity via IAM; GitHub Actions assumes its deployment role with temporary credentials. |
| **GitHub OIDC** | Establishes GitHub Actions identity for role assumption without long-lived AWS access keys. The trust policy is scoped to the configured repository and branch subject. |
| **Amazon S3** | Stores encrypted, versioned Terraform state. The monitoring design also stores canary artifacts and a single recovery controller state object. |
| **CloudWatch Logs** | Stores Lambda logs. The app log group is configured for 30-day retention. |
| **CloudWatch Synthetics** | Optional five-minute canary runs read-only endpoint checks against the public app URL. |
| **CloudWatch alarms** | Optional alarms detect repeated canary failures and Lambda Function URL 5xx responses. |
| **Amazon SNS** | Optional email notifications for alarm and recovery events. The email recipient must confirm the subscription. |
| **AWS Backup** | Optional twice-daily DSQL backup plan with 35-day retention. It does not prove a restore has been tested. |

### Terraform roots and state

| Root | Manages | Applied by normal app workflow? |
|---|---|---|
| `terraform/` | ECR, app Lambda, alias, public Function URL, execution role, GitHub Actions OIDC role/policy, and app logs. | Yes, for eligible pushes to `main`. |
| `terraform/dsql/` | Production Aurora DSQL cluster. Uses a separate state key, deletion protection, `prevent_destroy`, and an expected-account check. | No. CI initializes and validates it only. |
| `terraform/monitoring/` | Synthetics canary, artifact bucket, alarms, SNS, recovery Lambda and S3 state, and AWS Backup plan. | No. CI initializes and validates it only. |

The app and monitoring Terraform roots use remote S3 state with encryption and
Terraform's S3 lockfile mechanism. The state bootstrap script creates a private,
versioned, encrypted state bucket and migrates local Terraform workspaces. That
migration can include unrelated workspaces from the local Terraform data
directory, so inspect the script and local state before running it.

### Delivery and release safety

The GitHub workflow builds the app container for pull request validation. On an
eligible push to `main`, it assumes the AWS role, publishes a uniquely SHA-tagged
image, waits for ECR scan results, and blocks deployment for any high or critical
findings.

The deployment script captures the prior Lambda version and its `APP_VERSION`,
applies the app Terraform root, and checks readiness, expected release version,
and catalog content through the alias URL. It marks a version known-good only
after the smoke test passes. On failure it tries to restore the prior alias
version and verifies that release. A new function has no previous release to
restore.

An initial migration from an unqualified Function URL retains the old endpoint
until the alias-qualified endpoint passes its health check, then removes the old
endpoint. This is a one-time public URL change.

### Optional monitoring and recovery

When separately applied, the Synthetics canary checks:

1. `/health/live`
2. `/health/ready`
3. `/version` for a production environment
4. `/products` for a non-empty catalog

CloudWatch alarms trigger after two consecutive five-minute periods for the
configured failure metrics. They can notify SNS and invoke the recovery Lambda.

The recovery controller does **not** roll back on an alarm alone. It requires the
alarm to remain active, a candidate release within the 60-minute rollback
window, a valid last-known-good alias marker, failed candidate GET probes, and
passing baseline probes. If both versions fail, it notifies but does not switch
the alias. This avoids treating shared dependency outages as release regressions.
It does not place synthetic orders or test writes.

The recovery controller uses conditional S3 writes and ETags for an exclusive
lock, checks a unique owner token before release, deduplicates alarm transitions,
retains incident records for 30 days (up to 20,000), allows up to two attempts
per transition, and applies a 15-minute cooldown after rollback. Its 420-second
lock lease exceeds the recovery Lambda's 300-second timeout. The lock prevents
concurrent recovery work; it does not reserve Lambda concurrency.

## Security boundaries and limitations

- The Function URL is public and unauthenticated. The admin bearer token protects
  only the order-management API; it does not authenticate customers or protect
  order placement.
- No rate limiter, WAF, customer accounts, payment processor, or catalog
  management interface is included.
- `ADMIN_API_TOKEN` is configured as a Lambda environment variable and is
  therefore represented in Terraform state. Restrict state access and keep the
  state bucket private and encrypted.
- The normal deployment role intentionally cannot modify IAM permissions. An
  administrator must apply IAM policy changes, including DSQL access, through
  the authorized infrastructure process.
- The optional monitor checks GET endpoints only. It does not validate writes.
- DSQL backups are planned twice daily with 35-day retention, but no restore
  drill or production cutover is documented as completed. The 24-hour RPO and
  4-hour RTO are objectives, not verified guarantees.
- Applying the DSQL or monitoring roots may create billable resources. The
  monitoring README estimate put five-minute canary runs at approximately
  $10.37/month at the cited rate before free-tier allowance; actual total cost,
  especially DSQL backup storage, depends on usage and must be estimated before
  applying.
