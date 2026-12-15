#!/usr/bin/env bash
#
# Build the SPA and deploy it to Firebase Hosting.
#
#   ./scripts/deploy-frontend.sh
#
# Hosting rewrites /api/** to the Cloud Run service, so the browser talks to ONE origin: no CORS
# preflight, and the WebSocket upgrade takes the same path it takes in local dev.

set -euo pipefail

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-southeast1}"
SERVICE="${SERVICE:-quizrush-api}"

cd "$(dirname "$0")/.."

if ! gcloud run services describe "$SERVICE" --project "$PROJECT" --region "$REGION" >/dev/null 2>&1; then
  echo "Cloud Run service '$SERVICE' not found. Run ./scripts/deploy-backend.sh first." >&2
  exit 1
fi

API_URL="$(gcloud run services describe "$SERVICE" \
  --project "$PROJECT" --region "$REGION" --format='value(status.url)')"
echo "==> API: $API_URL"

echo "==> building"
cd frontend
corepack enable >/dev/null 2>&1 || true
pnpm install --frozen-lockfile
pnpm build

# Point the rewrite at the real service and region.
TMP_CONFIG="$(mktemp)"
trap 'rm -f "$TMP_CONFIG"' EXIT
sed -e "s|__API_SERVICE__|${SERVICE}|g" -e "s|asia-southeast1|${REGION}|g" firebase.json > "$TMP_CONFIG"
cp "$TMP_CONFIG" firebase.json

echo "==> deploying to Firebase Hosting"
npx --yes firebase-tools@latest deploy \
  --only hosting \
  --project "$PROJECT" \
  --non-interactive

# Restore the placeholder so the committed file stays environment-agnostic.
sed -i.bak "s|\"serviceId\": \"${SERVICE}\"|\"serviceId\": \"__API_SERVICE__\"|" firebase.json && rm -f firebase.json.bak

echo
echo "==> live at https://${PROJECT}.web.app"
