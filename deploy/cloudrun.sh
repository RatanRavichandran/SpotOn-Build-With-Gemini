#!/usr/bin/env bash
# Build and deploy the Spot On backend to Cloud Run.
# Usage: bash deploy/cloudrun.sh [PROJECT_ID] [ALLOWED_ORIGIN]
#   PROJECT_ID      defaults to `gcloud config get-value project`
#   ALLOWED_ORIGIN  the web app's origin (e.g. https://spot-on.vercel.app); defaults to $ALLOWED_ORIGIN.
#                   Without it the backend rejects every browser; re-run with the Vercel URL once known.
#   TEST_TOKEN_SECRET optional Secret Manager secret name holding SPOT_ON_TEST_TOKEN (harness runs only).
#   MIN_INSTANCES   instances kept warm (default 1).
#   CALLS_PER_IP_HOUR, MAX_CONCURRENT  optional limits (backend defaults 3 and 5).
#   JUDGE_TOKEN_SECRET optional Secret Manager secret name holding JUDGE_TOKEN (judge links skip the per-visitor limit).
#   NO_TRAFFIC=1    deploy a new revision that gets NO traffic, reachable only at its tag URL (REVISION_TAG, default
#                   kb-staging). Test it, then send traffic with `gcloud run services update-traffic spot-on-api
#                   --to-latest`. For a browser test from `npm run dev`, pass http://localhost:5173 as ALLOWED_ORIGIN.
#   CHECK_LOCATION  optional checker Vertex location override (default: global).
#   AFTER_CALL_AGENT_ID accepts a full Agent Engine resource name.
set -euo pipefail

PROJECT_ID="${1:-$(gcloud config get-value project 2>/dev/null || true)}"
if [ -z "$PROJECT_ID" ] || [ "$PROJECT_ID" = "(unset)" ]; then
  echo "usage: bash deploy/cloudrun.sh [PROJECT_ID] [ALLOWED_ORIGIN]  (or: gcloud config set project <id>)" >&2
  exit 1
fi
ALLOWED_ORIGIN="${2:-${ALLOWED_ORIGIN:-}}"
if [ -z "$ALLOWED_ORIGIN" ]; then
  echo "warning: no ALLOWED_ORIGIN given; browsers will be refused until you redeploy with the web app's origin" >&2
fi

REGION="asia-south1"
LOCATION="${GOOGLE_CLOUD_LOCATION:-$REGION}"
CHECK_LOCATION="${CHECK_LOCATION:-global}"
MIN_INSTANCES="${MIN_INSTANCES:-1}"
LIMIT_VARS=""
[ -n "${CALLS_PER_IP_HOUR:-}" ] && LIMIT_VARS="${LIMIT_VARS},CALLS_PER_IP_HOUR=${CALLS_PER_IP_HOUR}"
[ -n "${MAX_CONCURRENT:-}" ] && LIMIT_VARS="${LIMIT_VARS},MAX_CONCURRENT=${MAX_CONCURRENT}"
TRAFFIC_FLAGS=()
if [ "${NO_TRAFFIC:-}" = "1" ]; then
  TRAFFIC_FLAGS=(--no-traffic --tag "${REVISION_TAG:-kb-staging}")
fi
cd "$(dirname "$0")/.."

# "Ask about the project" answers from backend/project_index.json; refresh it so it matches this code.
# Only chunks that changed are re-embedded. Needs Python with requirements.txt and Vertex credentials.
GOOGLE_CLOUD_PROJECT="$PROJECT_ID" PYTHONPATH=. "${PYTHON:-python}" scripts/build_project_index.py

gcloud run deploy spot-on-api \
  --project "$PROJECT_ID" \
  --source . \
  --region "$REGION" \
  --service-account "spot-on-run@${PROJECT_ID}.iam.gserviceaccount.com" \
  --min-instances "$MIN_INSTANCES" \
  --max-instances 3 \
  --timeout 3600 \
  --session-affinity \
  --allow-unauthenticated \
  ${TRAFFIC_FLAGS[@]+"${TRAFFIC_FLAGS[@]}"} \
  --set-env-vars "ALLOWED_ORIGIN=${ALLOWED_ORIGIN},GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${LOCATION},CHECK_LOCATION=${CHECK_LOCATION},GOOGLE_GENAI_USE_VERTEXAI=true,VAIS_DATASTORE_ID=${VAIS_DATASTORE_ID:-},AFTER_CALL_AGENT_ID=${AFTER_CALL_AGENT_ID:-}${LIMIT_VARS}" \
  --set-secrets "GEMINI_API_KEY=gemini-api-key:latest${TEST_TOKEN_SECRET:+,SPOT_ON_TEST_TOKEN=${TEST_TOKEN_SECRET}:latest}${JUDGE_TOKEN_SECRET:+,JUDGE_TOKEN=${JUDGE_TOKEN_SECRET}:latest}"

if [ "${NO_TRAFFIC:-}" = "1" ]; then
  TAG_URL="$(gcloud run services describe spot-on-api --project "$PROJECT_ID" --region "$REGION" --format "value(status.traffic.filter(tag=${REVISION_TAG:-kb-staging}).url)" 2>/dev/null || true)"
  echo "New revision deployed with no traffic. Tag URL: ${TAG_URL:-see the Cloud Run console, tag ${REVISION_TAG:-kb-staging}}"
  echo "Live traffic still goes to the previous revision. Check: curl <tag url>/health"
  exit 0
fi
URL="$(gcloud run services describe spot-on-api --project "$PROJECT_ID" --region "$REGION" --format 'value(status.url)')"
echo "Deployed: $URL"
echo "Set VITE_BACKEND_URL=wss://${URL#https://} in Vercel, and check: curl $URL/health"
