#!/usr/bin/env bash
# Relay mode only (redStarSource = "webhook-relay"); not needed by default.
# Prints the URL to paste into the game's corporation webhook setting.
# Run in AWS CloudShell. Treat the output like a password: anyone with it can post data.
set -euo pipefail
REGION="${AWS_REGION:-us-east-2}"
out() {
  aws cloudformation describe-stacks --region "$REGION" --stack-name HadesStarHub \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}
BASE="$(out WebhookBaseUrl)"
SECRET="$(aws secretsmanager get-secret-value --region "$REGION" --secret-id "$(out IngestSecretArn)" \
  --query SecretString --output text)"
echo "${BASE}${SECRET}"
