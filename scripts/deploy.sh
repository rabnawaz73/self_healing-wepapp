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

PREVIOUS_LAMBDA_VERSION=""
PREVIOUS_APP_VERSION=""
PRESERVE_LEGACY_FUNCTION_URL=false
DEPLOYMENT_STARTED=false

rollback_after_failure() {
  local exit_code=$?
  trap - EXIT

  if [[ "$exit_code" -ne 0 && "$DEPLOYMENT_STARTED" == true ]]; then
    if [[ -n "$PREVIOUS_LAMBDA_VERSION" ]]; then
      echo "Deployment health check failed; restoring Lambda alias $LAMBDA_ALIAS to Lambda version $PREVIOUS_LAMBDA_VERSION (application version $PREVIOUS_APP_VERSION)." >&2
      if ! PREVIOUS_LAMBDA_VERSION="$PREVIOUS_LAMBDA_VERSION" \
        PREVIOUS_APP_VERSION="$PREVIOUS_APP_VERSION" \
        PRESERVE_LEGACY_FUNCTION_URL="$PRESERVE_LEGACY_FUNCTION_URL" \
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

    PREVIOUS_LAMBDA_VERSION="$(aws lambda publish-version \
      --function-name "$FUNCTION_NAME" \
      --query Version \
      --output text)"
    aws lambda create-alias \
      --function-name "$FUNCTION_NAME" \
      --name "$LAMBDA_ALIAS" \
      --function-version "$PREVIOUS_LAMBDA_VERSION" >/dev/null
    alias_result="$PREVIOUS_LAMBDA_VERSION"
  }
  PREVIOUS_LAMBDA_VERSION="$alias_result"

  PREVIOUS_APP_VERSION="$(aws lambda get-function-configuration \
    --function-name "$FUNCTION_NAME" \
    --qualifier "$PREVIOUS_LAMBDA_VERSION" \
    --query 'Environment.Variables.APP_VERSION' \
    --output text)" || {
    echo "Could not read the previous version's application version; refusing to deploy without a verifiable rollback." >&2
    exit 1
  }
  if [[ -z "$PREVIOUS_APP_VERSION" || "$PREVIOUS_APP_VERSION" == "None" ]]; then
    echo "The previous Lambda version has no APP_VERSION; refusing to deploy without a verifiable rollback." >&2
    exit 1
  fi

  legacy_url_result="$(aws lambda get-function-url-config \
    --function-name "$FUNCTION_NAME" \
    --query FunctionUrl \
    --output text 2>&1)" || {
    if [[ "$legacy_url_result" != *"ResourceNotFoundException"* ]]; then
      printf '%s\n' "$legacy_url_result" >&2
      exit 1
    fi
    legacy_url_result=""
  }
  if [[ -n "$legacy_url_result" && "$legacy_url_result" != "None" ]]; then
    PRESERVE_LEGACY_FUNCTION_URL=true
  fi

  if ! terraform state list | grep -Fxq 'aws_lambda_alias.live[0]'; then
    terraform import -input=false \
      -var="image_uri=$IMAGE_URI" \
      -var="app_version=$APP_VERSION" \
      'aws_lambda_alias.live[0]' \
      "$FUNCTION_NAME/$LAMBDA_ALIAS"
  fi
fi

DEPLOYMENT_STARTED=true
terraform apply -auto-approve -input=false \
  -var="image_uri=$IMAGE_URI" \
  -var="app_version=$APP_VERSION" \
  -var="preserve_legacy_function_url=$PRESERVE_LEGACY_FUNCTION_URL"

FUNCTION_URL="$(terraform output -raw function_url)"
python "$ROOT_DIR/scripts/health_check.py" "$FUNCTION_URL" --expected-version "$APP_VERSION"
CURRENT_LAMBDA_VERSION="$(aws lambda get-alias \
  --function-name "$FUNCTION_NAME" \
  --name "$LAMBDA_ALIAS" \
  --query FunctionVersion \
  --output text)"
bash "$ROOT_DIR/scripts/mark_known_good.sh" \
  "$FUNCTION_NAME" "$LAMBDA_ALIAS" "$CURRENT_LAMBDA_VERSION" "$APP_VERSION"
DEPLOYMENT_STARTED=false

if [[ "$PRESERVE_LEGACY_FUNCTION_URL" == true ]]; then
  echo "Alias URL is healthy; removing the former unqualified Function URL."
  if ! terraform apply -auto-approve -input=false \
    -var="image_uri=$IMAGE_URI" \
    -var="app_version=$APP_VERSION" \
    -var="preserve_legacy_function_url=false"; then
    echo "Deployment is healthy at $FUNCTION_URL, but legacy Function URL cleanup failed; inspect Terraform state before retrying." >&2
    exit 1
  fi
fi

FINAL_FUNCTION_URL="$(terraform output -raw function_url)"
if [[ "$FINAL_FUNCTION_URL" != "$FUNCTION_URL" ]]; then
  echo "The alias Function URL changed during legacy URL cleanup; inspect Terraform outputs before using the endpoint." >&2
  exit 1
fi

echo "Deployment $APP_VERSION is healthy at $FUNCTION_URL"
