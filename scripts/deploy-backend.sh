#!/usr/bin/env bash
#
# Build, migrate and deploy the API to Cloud Run.
#
#   ./scripts/deploy-backend.sh
#
# Wraps cloudbuild.yaml, then smoke-tests the deployed revision. A deploy that reports success
# without checking readiness is only half a deploy.

set -euo pipefail

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-southeast1}"
SERVICE="${SERVICE:-quizrush-api}"
CONNECTOR="${CONNECTOR:-quizrush-connector}"

cd "$(dirname "$0")/.."

echo "==> deploying $SERVICE to $PROJECT / $REGION"

gcloud builds submit \
  --project "$PROJECT" \
  --config cloudbuild.yaml \
  --substitutions="_REGION=${REGION},_SERVICE=${SERVICE},_VPC_CONNECTOR=${CONNECTOR}" \
  .

API_URL="$(gcloud run services describe "$SERVICE" \
  --project "$PROJECT" --region "$REGION" --format='value(status.url)')"

echo
echo "==> deployed: $API_URL"

echo "==> liveness"
curl -fsS "${API_URL}/api/v1/health" && echo

echo "==> readiness (reports postgres and redis separately)"
READY="$(curl -fsS "${API_URL}/api/v1/health/ready" || true)"
echo "$READY"

# `degraded` means Redis is unreachable: the service still works but cross-instance fan-out is
# off, so a multi-instance deploy would silently split participants into separate rooms. Worth
# shouting about, not worth failing the deploy over (docs/05 §5.4).
case "$READY" in
  *'"status":"degraded"'*)
    echo
    echo "WARNING: Redis is unreachable. Check the VPC connector ($CONNECTOR) and REDIS_URL"
    echo "         in the quizrush-env secret before running more than one instance."
    ;;
esac

cat <<EOF

Next:
  ./scripts/deploy-frontend.sh          # uses this URL via a Hosting rewrite
  ./scripts/seed-remote.sh              # create the demo quiz in the deployed database
EOF
