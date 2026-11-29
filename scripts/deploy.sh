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

export TF_WORKSPACE="$TERRAFORM_WORKSPACE"

PREVIOUS_VERSION=""
DEPLOYMENT_STARTED=false

rollback_after_failure() {
  local exit_code=$?
  trap - EXIT

  if [[ "$exit_code" -ne 0 && "$DEPLOYMENT_STARTED" == true ]]; then
    if [[ -n "$PREVIOUS_VERSION" ]]; then
      echo "Deployment health check failed; restoring Lambda alias $LAMBDA_ALIAS to version $PREVIOUS_VERSION." >&2
      if ! PREVIOUS_VERSION="$PREVIOUS_VERSION" \
        IMAGE_URI="$IMAGE_URI" \
        APP_VERSION="$APP_VERSION" \
        AWS_REGION="$AWS_REGION" \
        FUNCTION_NAME="$FUNCTION_NAME" \
        LAMBDA_ALIAS="$LAMBDA_ALIAS" \
        TERRAFORM_WORKSPACE="$TERRAFORM_WORKSPACE" \
        bash "$ROOT_DIR/scripts/rollback.sh"; then
        echo "Rollback failed; inspect the Lambda alias and Terraform state before retrying." >&2
      fi
    else
      echo "Deployment failed before a prior healthy alias version was available; automatic rollback is not possible." >&2
    fi
  fi

  exit "$exit_code"
}
trap rollback_after_failure EXIT

cd "$TERRAFORM_DIR"
terraform init -input=false
terraform workspace select "$TF_WORKSPACE"

function_result="$(aws lambda get-function \
  --function-name "$FUNCTION_NAME" \
  --query 'Configuration.FunctionName' \
  --output text 2>&1)" || {
  if [[ "$function_result" != *"ResourceNotFoundException"* ]]; then
    printf '%s\n' "$function_result" >&2
    exit 1
  fi
  function_result=""
}

if [[ -n "$function_result" ]]; then
  alias_result="$(aws lambda get-alias \
    --function-name "$FUNCTION_NAME" \
    --name "$LAMBDA_ALIAS" \
    --query FunctionVersion \
    --output text 2>&1)" || {
    if [[ "$alias_result" != *"ResourceNotFoundException"* ]]; then
      printf '%s\n' "$alias_result" >&2
      exit 1
    fi

    PREVIOUS_VERSION="$(aws lambda publish-version \
      --function-name "$FUNCTION_NAME" \
      --query Version \
      --output text)"
    aws lambda create-alias \
      --function-name "$FUNCTION_NAME" \
      --name "$LAMBDA_ALIAS" \
      --function-version "$PREVIOUS_VERSION" >/dev/null
    alias_result="$PREVIOUS_VERSION"
  }
  PREVIOUS_VERSION="$alias_result"

  if ! terraform state list | grep -Fxq 'aws_lambda_alias.live[0]'; then
    terraform import -input=false \
      -var="image_uri=$IMAGE_URI" \
      -var="app_version=$APP_VERSION" \
      'aws_lambda_alias.live[0]' \
      "$FUNCTION_NAME:$LAMBDA_ALIAS"
  fi
fi

DEPLOYMENT_STARTED=true
terraform apply -auto-approve -input=false \
  -var="image_uri=$IMAGE_URI" \
  -var="app_version=$APP_VERSION"

FUNCTION_URL="$(terraform output -raw function_url)"
python "$ROOT_DIR/scripts/health_check.py" "$FUNCTION_URL" --expected-version "$APP_VERSION"
DEPLOYMENT_STARTED=false
echo "Deployment $APP_VERSION is healthy at $FUNCTION_URL"
