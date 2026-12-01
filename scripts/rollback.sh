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
: "${PREVIOUS_LAMBDA_VERSION:?PREVIOUS_LAMBDA_VERSION must be set}"
: "${PREVIOUS_APP_VERSION:?PREVIOUS_APP_VERSION must be set}"
PRESERVE_LEGACY_FUNCTION_URL="${PRESERVE_LEGACY_FUNCTION_URL:-false}"

export TF_WORKSPACE="$TERRAFORM_WORKSPACE"

cd "$TERRAFORM_DIR"
terraform init -input=false
terraform apply -auto-approve -input=false \
  -var="image_uri=$IMAGE_URI" \
  -var="app_version=$APP_VERSION" \
  -var="lambda_version_override=$PREVIOUS_LAMBDA_VERSION" \
  -var="preserve_legacy_function_url=$PRESERVE_LEGACY_FUNCTION_URL"

FUNCTION_URL="$(terraform output -raw function_url)"
python "$ROOT_DIR/scripts/health_check.py" \
  "$FUNCTION_URL" \
  --expected-version "$PREVIOUS_APP_VERSION"
bash "$ROOT_DIR/scripts/mark_known_good.sh" \
  "$FUNCTION_NAME" "$LAMBDA_ALIAS" "$PREVIOUS_LAMBDA_VERSION" "$PREVIOUS_APP_VERSION"

echo "Rollback verified: $FUNCTION_NAME:$LAMBDA_ALIAS serves Lambda version $PREVIOUS_LAMBDA_VERSION (application version $PREVIOUS_APP_VERSION)"
