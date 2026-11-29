#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
TERRAFORM_DIR="$ROOT_DIR/terraform"
FUNCTION_NAME="${FUNCTION_NAME:-cloudrescue}"
LAMBDA_ALIAS="${LAMBDA_ALIAS:-live}"
TERRAFORM_WORKSPACE="${TERRAFORM_WORKSPACE:-cloudrescue-888583764374}"

: "${AWS_REGION:?AWS_REGION must be set}"
: "${IMAGE_URI:?IMAGE_URI must be set}"
: "${APP_VERSION:?APP_VERSION must be set}"
: "${PREVIOUS_VERSION:?PREVIOUS_VERSION must be set}"

export TF_WORKSPACE="$TERRAFORM_WORKSPACE"

cd "$TERRAFORM_DIR"
terraform init -input=false
terraform workspace select "$TF_WORKSPACE"
terraform apply -auto-approve -input=false \
  -var="image_uri=$IMAGE_URI" \
  -var="app_version=$APP_VERSION" \
  -var="deployment_version=$PREVIOUS_VERSION"

FUNCTION_URL="$(terraform output -raw function_url)"
python "$ROOT_DIR/scripts/health_check.py" \
  "$FUNCTION_URL" \
  --expected-version "$PREVIOUS_VERSION"

echo "Rollback verified: $FUNCTION_NAME:$LAMBDA_ALIAS serves version $PREVIOUS_VERSION"
