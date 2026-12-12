#!/usr/bin/env bash
set -euo pipefail
export COMPOSE_FILE=deploy/compose/compose.yml:tests/fixtures/alerts/compose.yml
export COMPOSE_PROJECT_NAME=opspilot-m3-ci
export WEB_PORT=18084
export OPSPILOT_TEST_ORIGIN=http://127.0.0.1:18084
export PUBLIC_ORIGIN="$OPSPILOT_TEST_ORIGIN"
export UIT_MODELS_ENABLED=false

if [[ -n "$(docker ps -aq --filter label=com.docker.compose.project=opspilot-m3-ci)" ||
      -n "$(docker volume ls -q --filter label=com.docker.compose.project=opspilot-m3-ci)" ||
      -n "$(docker network ls -q --filter label=com.docker.compose.project=opspilot-m3-ci)" ]]; then
  echo 'The disposable M3 project name is already in use.'
  exit 1
fi

export OPSPILOT_M3_FIXTURES POSTGRES_PASSWORD OPSPILOT_TEST_ADMIN_PASSWORD
OPSPILOT_M3_FIXTURES=$(mktemp -d /tmp/opspilot-m3.XXXXXXXXXX)
chmod 0755 "$OPSPILOT_M3_FIXTURES"
mkdir -m 0755 "$OPSPILOT_M3_FIXTURES"/{secrets,receiver}
POSTGRES_PASSWORD=$(openssl rand -hex 24)
OPSPILOT_TEST_ADMIN_PASSWORD=$(openssl rand -hex 24)
cleanup() {
  local result=$?
  if [[ $result -ne 0 ]]; then
    docker compose logs --tail=25 api alertmanager incident_relay || true
  fi
  docker compose down --volumes --remove-orphans
  test -z "$(docker ps -aq --filter label=com.docker.compose.project=opspilot-m3-ci)"
  test -z "$(docker volume ls -q --filter label=com.docker.compose.project=opspilot-m3-ci)"
  case "$OPSPILOT_M3_FIXTURES" in
    /tmp/opspilot-m3.*) rm -rf -- "$OPSPILOT_M3_FIXTURES" ;;
    *) echo 'Unexpected disposable fixture directory'; return 1 ;;
  esac
}
trap cleanup EXIT

docker compose config --quiet
docker compose up --build --wait --wait-timeout 120 api web incident_relay
docker compose run --rm migrate alembic current --check-heads
docker compose run --rm migrate alembic check
printf '%s\n' "$OPSPILOT_TEST_ADMIN_PASSWORD" | docker compose run --rm -T migrate \
  python -m opspilot.modules.identity.bootstrap --workspace 'Alerts CI' --email m1-admin@example.com --password-stdin
python3 tests/smoke/incidents.py setup
docker compose up -d --no-deps alertmanager
docker compose exec -T api python - < tests/smoke/seed_alertmanager.py
python3 tests/smoke/incidents.py verify
# Seed the terminal state a later verification worker will produce.
docker compose exec -T postgres sh -c \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
UPDATE incidents SET status = 'RESOLVED', version = version + 1
WHERE title = 'Synthetic verified recovery' AND status = 'OPEN';
SQL
python3 tests/smoke/incidents.py recovered

delivery_status() {
  docker compose exec -T postgres sh -c \
    'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At' <<'SQL'
SELECT o.state || '|' || j.state
FROM outbox_events o
JOIN incidents i ON i.id::text = o.payload->>'incident_id' AND i.environment_id = o.environment_id
JOIN jobs j ON j.id::text = o.payload->>'job_id' AND j.environment_id = o.environment_id
WHERE i.title = 'BrokerGap';
SQL
}
docker compose stop redis
python3 tests/smoke/incidents.py outage
during=$(delivery_status)
[[ "$during" == 'PENDING|QUEUED' || "$during" == 'SENDING|QUEUED' ]]
docker compose up -d --wait redis
for _ in $(seq 1 35); do
  if [[ "$(delivery_status)" == 'SENT|SUCCEEDED' ]]; then break; fi
  sleep 1
done
[[ "$(delivery_status)" == 'SENT|SUCCEEDED' ]]
[[ "$(docker compose exec -T redis redis-cli XLEN opspilot:incident-events)" == '1' ]]
echo 'E2E-16: the relay recovered the pending event and Redis acknowledged it'

python3 tests/smoke/agents.py prepare
# Simulate a worker lost after claiming one job on this disposable database.
docker compose exec -T postgres sh -c \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
UPDATE jobs j SET state = 'RUNNING', lease_until = now() - interval '1 second'
FROM investigations r JOIN incidents i ON i.id = r.incident_id
WHERE j.id = r.id AND j.environment_id = r.environment_id AND i.title = 'Expired agent lease';
SQL
docker compose up -d agent_worker
python3 tests/smoke/agents.py complete
python3 tests/smoke/agents.py models-disabled

# No UIT key or egress is configured in this disposable stack.
export UIT_MODELS_ENABLED=true
docker compose up -d --wait --wait-timeout 90 api web agent_worker
python3 tests/smoke/agents.py models-enabled
