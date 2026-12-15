#!/usr/bin/env bash
#
# One-time GCP bootstrap for QuizRush.
#
#   PROJECT=my-project ./scripts/setup-gcp.sh
#
# Creates: APIs, Artifact Registry, a runtime service account, Cloud SQL (Postgres),
# Memorystore (Redis), a VPC connector, and the env secret. Safe to re-run — every step
# tolerates "already exists", so this doubles as a way to repair a partial setup.

set -euo pipefail

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-southeast1}"
REPO="${REPO:-quizrush}"
SA_NAME="quizrush-run"
SA="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"
SQL_INSTANCE="${SQL_INSTANCE:-quizrush-pg}"
REDIS_INSTANCE="${REDIS_INSTANCE:-quizrush-redis}"
CONNECTOR="${CONNECTOR:-quizrush-connector}"
DB_NAME="quizrush"
DB_USER="quizrush"

if [[ -z "$PROJECT" ]]; then
  echo "PROJECT is not set and no gcloud default project is configured." >&2
  exit 1
fi

echo "==> project=$PROJECT region=$REGION"
gcloud config set project "$PROJECT" >/dev/null

step() { echo; echo "==> $*"; }
ok()   { echo "    (already exists — continuing)"; }

step "Enabling APIs"
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  sqladmin.googleapis.com \
  redis.googleapis.com \
  vpcaccess.googleapis.com \
  compute.googleapis.com

step "Artifact Registry: $REPO"
gcloud artifacts repositories create "$REPO" \
  --repository-format=docker --location="$REGION" \
  --description="QuizRush container images" 2>/dev/null || ok

step "Runtime service account: $SA"
gcloud iam service-accounts create "$SA_NAME" \
  --display-name="QuizRush Cloud Run runtime" 2>/dev/null || ok

# Least privilege: read its own secret, connect to Cloud SQL, write telemetry. Nothing else.
for role in \
  roles/secretmanager.secretAccessor \
  roles/cloudsql.client \
  roles/logging.logWriter \
  roles/monitoring.metricWriter
do
  gcloud projects add-iam-policy-binding "$PROJECT" \
    --member="serviceAccount:${SA}" --role="$role" --condition=None >/dev/null
  echo "    granted $role"
done

step "Cloud SQL (Postgres 16): $SQL_INSTANCE"
if ! gcloud sql instances describe "$SQL_INSTANCE" >/dev/null 2>&1; then
  # db-g1-small is the smallest tier that is not shared-core; fine for a demo, and the first
  # thing to raise for real traffic.
  gcloud sql instances create "$SQL_INSTANCE" \
    --database-version=POSTGRES_16 \
    --tier=db-g1-small \
    --region="$REGION" \
    --storage-auto-increase \
    --backup-start-time=18:00
else
  ok
fi

gcloud sql databases create "$DB_NAME" --instance="$SQL_INSTANCE" 2>/dev/null || ok

DB_PASSWORD="$(openssl rand -base64 24 | tr -d '/+=' | head -c 24)"
if gcloud sql users list --instance="$SQL_INSTANCE" --format='value(name)' | grep -qx "$DB_USER"; then
  echo "    user $DB_USER exists — rotating its password"
  gcloud sql users set-password "$DB_USER" --instance="$SQL_INSTANCE" --password="$DB_PASSWORD"
else
  gcloud sql users create "$DB_USER" --instance="$SQL_INSTANCE" --password="$DB_PASSWORD"
fi

step "Memorystore (Redis): $REDIS_INSTANCE"
if ! gcloud redis instances describe "$REDIS_INSTANCE" --region="$REGION" >/dev/null 2>&1; then
  # BASIC tier: no replica. Redis here is derived state that rebuilds from Postgres (ADR-004),
  # so paying for STANDARD_HA would buy availability we already designed around.
  gcloud redis instances create "$REDIS_INSTANCE" \
    --size=1 --region="$REGION" --redis-version=redis_7_0 --tier=BASIC
else
  ok
fi

REDIS_HOST="$(gcloud redis instances describe "$REDIS_INSTANCE" --region="$REGION" --format='value(host)')"
REDIS_PORT="$(gcloud redis instances describe "$REDIS_INSTANCE" --region="$REGION" --format='value(port)')"

step "Serverless VPC connector: $CONNECTOR"
# Memorystore has no public IP, so Cloud Run can only reach it through a connector.
if ! gcloud compute networks vpc-access connectors describe "$CONNECTOR" --region="$REGION" >/dev/null 2>&1; then
  gcloud compute networks vpc-access connectors create "$CONNECTOR" \
    --region="$REGION" --network=default --range=10.8.0.0/28 \
    --min-instances=2 --max-instances=3
else
  ok
fi

CONNECTION_NAME="$(gcloud sql instances describe "$SQL_INSTANCE" --format='value(connectionName)')"
APP_SECRET="$(openssl rand -base64 48 | tr -d '\n')"
# Generated, never defaulted — there is no fixed password to forget to change.
ADMIN_PASSWORD="${ADMIN_PASSWORD:-$(openssl rand -base64 18 | tr -d '/+=' | head -c 18)}"

step "Writing the env secret: quizrush-env"
# The WHOLE environment is one secret, mounted as a file. One secret to rotate, one thing to
# audit — and the app just points ENV_FILE at the mount path.
ENV_FILE="$(mktemp)"
trap 'rm -f "$ENV_FILE"' EXIT
cat > "$ENV_FILE" <<EOF
ENV=production
LOG_JSON=true
LOG_LEVEL=INFO

# Cloud Run reaches Cloud SQL over the unix socket the runtime mounts for it.
DATABASE_URL=postgresql+asyncpg://${DB_USER}:${DB_PASSWORD}@/${DB_NAME}?host=/cloudsql/${CONNECTION_NAME}

REDIS_URL=redis://${REDIS_HOST}:${REDIS_PORT}/0
REDIS_KEY_PREFIX=quizrush

APP_SECRET=${APP_SECRET}

LEADERBOARD_FLUSH_MS=150
LEADERBOARD_TOP_N=20
CONNECTION_QUEUE_SIZE=100

FRONTEND_ORIGIN=https://${PROJECT}.web.app

# Admin console (docs/10). Generated here; empty would disable the admin API entirely.
ADMIN_PASSWORD=${ADMIN_PASSWORD}

# AI quiz generation. Optional — leave empty and generation returns 503 while everything
# else works. Add a key with:  gcloud secrets versions add quizrush-env --data-file=-
GEMINI_API_KEY=${GEMINI_API_KEY:-}
GEMINI_MODEL=gemini-3.1-flash-lite
SIMULATION_MAX_BOTS=50
EOF

if gcloud secrets describe quizrush-env >/dev/null 2>&1; then
  gcloud secrets versions add quizrush-env --data-file="$ENV_FILE" >/dev/null
  echo "    added a new version"
else
  gcloud secrets create quizrush-env --data-file="$ENV_FILE" --replication-policy=automatic >/dev/null
  echo "    created"
fi

cat <<EOF

────────────────────────────────────────────────────────────────────
Setup complete.

  Cloud SQL connection : ${CONNECTION_NAME}
  Redis                : ${REDIS_HOST}:${REDIS_PORT}
  Secret               : quizrush-env
  Runtime SA           : ${SA}

The database password, APP_SECRET and ADMIN_PASSWORD were generated and written
ONLY into the secret. They are not printed here and not stored locally — read
them back (including the admin password you will need to sign in) with:

  gcloud secrets versions access latest --secret=quizrush-env

Next:
  ./scripts/deploy-backend.sh
  ./scripts/deploy-frontend.sh
────────────────────────────────────────────────────────────────────
EOF
