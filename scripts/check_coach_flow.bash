#!/usr/bin/env bash
# End-to-end check: POST /api/coach/flow (hamstrings, TARGET_MINUTES, default 20), then confirm it is listed by GET /api/coach/flows.
# Needs: server running locally with OPENAI_API_KEY and DEV_LOGIN=1 (or set TOKEN), and jq.
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:5000}"
TARGET_MINUTES="${TARGET_MINUTES:-20}"  # any 5-45

fail() { echo "FAIL: $1" >&2; exit 1; }

# Without TOKEN, sign in through the local-only endpoint (server started with DEV_LOGIN=1).
if [[ -z "${TOKEN:-}" ]]; then
  LOCATION=$(curl -s -o /dev/null -w '%{redirect_url}' "$BASE_URL/api/auth/dev")
  TOKEN="${LOCATION#*#}"
  [[ -n "$TOKEN" ]] || fail "no token: start the server with DEV_LOGIN=1 or set TOKEN"
fi

echo "# POST /api/coach/flow (hamstrings, ${TARGET_MINUTES} min)"
RESPONSE=$(curl -s -w '\n%{http_code}' -X POST "$BASE_URL/api/coach/flow" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"target_focus\": \"hamstrings\", \"target_duration_minutes\": ${TARGET_MINUTES}}")
STATUS="${RESPONSE##*$'\n'}"
BODY="${RESPONSE%$'\n'*}"
echo "$BODY" | jq
[[ "$STATUS" == "201" ]] || fail "expected HTTP 201, got $STATUS"

# Time bound: target +/-2 min (estimated_total_minutes is computed from the timeline); every exercise is timed.
echo "$BODY" | jq -e --argjson t "$TARGET_MINUTES" '
  (.routine_data.estimated_total_minutes - $t) as $d
  | .duration_minutes == $t
  and ((if $d < 0 then -$d else $d end) <= 2)
  and (.routine_data.blocks | length) > 0
  and ([.routine_data.blocks[].exercises[].allocated_seconds] | all(. != null and . > 0))
' > /dev/null || fail "flow is not ${TARGET_MINUTES} min +/-2 with timed exercises and at least one block"

FLOW_ID=$(echo "$BODY" | jq -r '.id')

echo "# GET /api/coach/flows"
curl -s "$BASE_URL/api/coach/flows" -H "Authorization: Bearer $TOKEN" \
  | jq -e --argjson id "$FLOW_ID" 'map(.id) | index($id) != null' > /dev/null \
  || fail "flow $FLOW_ID not found in GET /api/coach/flows"

echo "PASS: flow $FLOW_ID generated, within time bounds, persisted and listed"
