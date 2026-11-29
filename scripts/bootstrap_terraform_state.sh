#!/usr/bin/env bash
set -Eeuo pipefail

AWS_REGION="us-east-1"
AWS_ACCOUNT_ID="888583764374"
STATE_BUCKET="cloudrescue-terraform-state-888583764374-us-east-1"
TERRAFORM_WORKSPACE="cloudrescue-888583764374"
ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"

credentials="$(aws configure export-credentials --format env)" || {
  echo "AWS credentials are unavailable. Reauthenticate with 'aws login' and rerun this script." >&2
  exit 1
}
eval "$credentials"

actual_account="$(aws sts get-caller-identity --query Account --output text)"
if [[ "$actual_account" != "$AWS_ACCOUNT_ID" ]]; then
  echo "Refusing to configure Terraform state in AWS account $actual_account; expected $AWS_ACCOUNT_ID." >&2
  exit 1
fi

if ! aws s3api head-bucket --bucket "$STATE_BUCKET" >/dev/null 2>&1; then
  aws s3api create-bucket --bucket "$STATE_BUCKET" --region "$AWS_REGION"
fi

aws s3api put-public-access-block \
  --bucket "$STATE_BUCKET" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

aws s3api put-bucket-ownership-controls \
  --bucket "$STATE_BUCKET" \
  --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'

aws s3api put-bucket-versioning \
  --bucket "$STATE_BUCKET" \
  --versioning-configuration Status=Enabled

aws s3api put-bucket-encryption \
  --bucket "$STATE_BUCKET" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

bucket_policy="$(cat <<POLICY
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "DenyInsecureTransport",
    "Effect": "Deny",
    "Principal": "*",
    "Action": "s3:*",
    "Resource": [
      "arn:aws:s3:::$STATE_BUCKET",
      "arn:aws:s3:::$STATE_BUCKET/*"
    ],
    "Condition": {
      "Bool": {"aws:SecureTransport": "false"}
    }
  }]
}
POLICY
)"
aws s3api put-bucket-policy --bucket "$STATE_BUCKET" --policy "$bucket_policy"

cd "$ROOT_DIR/terraform"
terraform workspace select "$TERRAFORM_WORKSPACE"
terraform init -migrate-state
terraform workspace select "$TERRAFORM_WORKSPACE"
terraform state list >/dev/null

echo "Terraform state backend is ready in s3://$STATE_BUCKET."
echo "Local workspace states were migrated; continue using workspace $TERRAFORM_WORKSPACE for this account."
