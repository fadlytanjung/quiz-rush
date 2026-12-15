#!/usr/bin/env bash
#
# Create the demo quiz and an open DEMO01 session in the DEPLOYED database.
#
#   ./scripts/seed-remote.sh
#
# Runs as a Cloud Run job using the same image as the service, so it connects through the same
# Cloud SQL socket and the same secret. That is the point: no local database credentials, no
# psql tunnel, no second code path that can drift from the real one.

set -euo pipefail

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-southeast1}"
REPO="${REPO:-quizrush}"
SERVICE="${SERVICE:-quizrush-api}"
SA="quizrush-run@${PROJECT}.iam.gserviceaccount.com"
JOB="${SERVICE}-seed"

IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/api:latest"

echo "==> seeding via Cloud Run job: $JOB"

gcloud run jobs deploy "$JOB" \
  --project "$PROJECT" \
  --image "$IMAGE" \
  --region "$REGION" \
  --service-account "$SA" \
  --set-secrets /secrets/quizrush-env/latest=quizrush-env:latest \
  --set-env-vars ENV_FILE=/secrets/quizrush-env/latest \
  --command python --args -m,scripts.seed \
  --max-retries 1 --task-timeout 5m

gcloud run jobs execute "$JOB" --project "$PROJECT" --region "$REGION" --wait

echo
echo "==> the host token was printed in the job logs (it is shown exactly once):"
echo
gcloud logging read \
  "resource.type=cloud_run_job AND resource.labels.job_name=${JOB}" \
  --project "$PROJECT" --limit 25 --format='value(textPayload)' \
  | grep -E 'ht_|code=|Join at' || echo "  (no output captured — check: gcloud logging read)"
