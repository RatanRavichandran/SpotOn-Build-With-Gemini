#!/usr/bin/env bash
# Idempotent GCP bootstrap for Spot On. Usage: bash deploy/bootstrap.sh <PROJECT_ID>
set -uo pipefail

PROJECT_ID="${1:-}"
if [ -z "$PROJECT_ID" ]; then
  echo "usage: bash deploy/bootstrap.sh <PROJECT_ID>" >&2
  exit 1
fi

REGION="asia-south1"
SA_NAME="spot-on-run"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
BUDGET_AMOUNT="60"

gcloud config set project "$PROJECT_ID" >/dev/null

echo "== Enabling APIs"
gcloud services enable \
  aiplatform.googleapis.com firestore.googleapis.com discoveryengine.googleapis.com \
  bigquery.googleapis.com run.googleapis.com artifactregistry.googleapis.com \
  cloudbuild.googleapis.com secretmanager.googleapis.com cloudbilling.googleapis.com \
  billingbudgets.googleapis.com --project "$PROJECT_ID"

echo "== Service account"
gcloud iam service-accounts create "$SA_NAME" \
  --display-name "Spot On Cloud Run" --project "$PROJECT_ID" || true
sleep 15  # let the new service account propagate before binding roles
for ROLE in aiplatform.user datastore.user bigquery.dataEditor bigquery.jobUser \
            discoveryengine.viewer secretmanager.secretAccessor; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member "serviceAccount:${SA_EMAIL}" --role "roles/${ROLE}" \
    --condition=None >/dev/null || true
done

echo "== Firestore (native, ${REGION})"
gcloud firestore databases create --location "$REGION" --type firestore-native \
  --project "$PROJECT_ID" || true

echo "== BigQuery dataset spot_on (${REGION})"
bq --project_id "$PROJECT_ID" mk --dataset --location "$REGION" "${PROJECT_ID}:spot_on" || true

echo "== Artifact Registry repo spot-on"
gcloud artifacts repositories create spot-on --repository-format docker \
  --location "$REGION" --project "$PROJECT_ID" || true

echo "== Budget alert (\$${BUDGET_AMOUNT})"
BUDGET_FAILED=0
if ! BILLING_RAW="$(gcloud billing projects describe "$PROJECT_ID"     --format='value(billingAccountName)')"; then
  echo "billing lookup failed for ${PROJECT_ID}; skipping budget." >&2
  BUDGET_FAILED=1
else
  BILLING_ACCOUNT="${BILLING_RAW#billingAccounts/}"
  if [ -z "$BILLING_ACCOUNT" ]; then
    echo "No billing account linked to ${PROJECT_ID}; skipping budget." >&2
  elif ! EXISTING="$(gcloud billing budgets list --billing-account "$BILLING_ACCOUNT"       --filter="displayName=spot-on-${PROJECT_ID}" --format='value(name)')"; then
    echo "budget list failed; not creating budget to avoid duplicates." >&2
    BUDGET_FAILED=1
  elif [ -n "$EXISTING" ]; then
    echo "Budget spot-on-${PROJECT_ID} already exists; skipping."
  else
    gcloud billing budgets create --billing-account "$BILLING_ACCOUNT"       --display-name "spot-on-${PROJECT_ID}"       --filter-projects "projects/${PROJECT_ID}"       --budget-amount "${BUDGET_AMOUNT}USD"       --threshold-rule percent=0.5 --threshold-rule percent=0.9       --threshold-rule percent=1.0 || BUDGET_FAILED=1
  fi
fi

echo "== Done. Verify: gcloud firestore databases list --project ${PROJECT_ID}"
exit "$BUDGET_FAILED"
