#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "$#" -ne 4 ]]; then
  echo "Usage: mark_known_good.sh FUNCTION_NAME ALIAS VERSION APP_VERSION" >&2
  exit 2
fi

FUNCTION_NAME="$1"
LAMBDA_ALIAS="$2"
VERSION="$3"
APP_VERSION="$4"

if [[ ! "$VERSION" =~ ^[1-9][0-9]*$ ]]; then
  echo "Refusing to mark a non-numeric Lambda version as known good." >&2
  exit 2
fi
if [[ ! "$APP_VERSION" =~ ^[A-Za-z0-9._-]{1,128}$ ]]; then
  echo "Refusing to mark an invalid application version as known good." >&2
  exit 2
fi

REVISION_ID="$(aws lambda get-alias \
  --function-name "$FUNCTION_NAME" \
  --name "$LAMBDA_ALIAS" \
  --query RevisionId \
  --output text)"

aws lambda update-alias \
  --function-name "$FUNCTION_NAME" \
  --name "$LAMBDA_ALIAS" \
  --description "last-known-good=$VERSION;app=$APP_VERSION" \
  --revision-id "$REVISION_ID" \
  >/dev/null
