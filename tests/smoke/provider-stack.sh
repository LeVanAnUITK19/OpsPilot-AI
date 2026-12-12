#!/usr/bin/env bash
set -euo pipefail
export COMPOSE_FILE=deploy/compose/compose.yml:tests/fixtures/providers/compose.yml:tests/fixtures/providers/remediation-compose.yml:tests/fixtures/providers/cache-compose.yml
COMPOSE_FILE+=:deploy/compose/performance.yml:tests/fixtures/providers/performance-compose.yml
COMPOSE_FILE+=:tests/fixtures/providers/security-compose.yml
if [[ "${1:-}" == '--release-only' ]]; then
  docker_socket=${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}')}
  if [[ "$docker_socket" != unix:///* ]]; then
    echo 'The release rehearsal requires a local Docker socket.'
    exit 1
  fi
  COMPOSE_FILE+=:tests/fixtures/providers/release-compose.yml
fi
export CACHE_ANALYTICS_ENABLED=true
export SECURITY_CENTER_ENABLED=true RUNBOOKS_ENABLED=true AWS_READ_ENABLED=true GITHUB_READ_ENABLED=true
export COMPOSE_PROJECT_NAME=opspilot-m2-ci
export WEB_PORT=18082
export OPSPILOT_TEST_ORIGIN=http://127.0.0.1:18082

if docker network inspect opspilot-m2-providers >/dev/null 2>&1 ||
    [[ -n "$(docker ps -aq --filter label=com.docker.compose.project=opspilot-m2-ci)" ]] ||
    [[ -n "$(docker volume ls -q --filter label=com.docker.compose.project=opspilot-m2-ci)" ]] ||
    [[ -n "$(docker network ls -q --filter label=com.docker.compose.project=opspilot-m2-ci)" ]] ||
    [[ -n "$(docker ps -aq --filter label=k3d.cluster=opspilot-m2)" ]]; then
  echo 'The disposable M2 project name is already in use.'
  exit 1
fi

export OPSPILOT_M2_FIXTURES OPSPILOT_EXEC_FIXTURES OPSPILOT_M6_FIXTURES OPSPILOT_M8_FIXTURES
OPSPILOT_M2_FIXTURES=$(mktemp -d)
OPSPILOT_EXEC_FIXTURES=$(mktemp -d)
OPSPILOT_M6_FIXTURES=$(mktemp -d)
OPSPILOT_M8_FIXTURES=$(mktemp -d)
if [[ "${1:-}" == '--release-only' ]]; then
  export OPSPILOT_RELEASE_PRIVATE OPSPILOT_RELEASE_OUTPUT
  export POSTGRES_DB=opspilot POSTGRES_USER=opspilot
  export PUBLIC_ORIGIN="$OPSPILOT_TEST_ORIGIN"
  OPSPILOT_RELEASE_PRIVATE=$(mktemp -d /tmp/opspilot-release.XXXXXXXXXX)
  mkdir -p apps/web/test-results
  OPSPILOT_RELEASE_OUTPUT=$(mktemp -d "$PWD/apps/web/test-results/opspilot-release.XXXXXXXXXX")
  mkdir -m 0755 "$OPSPILOT_RELEASE_PRIVATE"/{receiver,sessions}
fi
export PERFORMANCE_POLICY_DIR PERFORMANCE_PROOF_DIR OPSPILOT_M7_TARGET
export PERFORMANCE_SANDBOX_SUBNET=172.30.97.0/24
PERFORMANCE_POLICY_DIR=$(mktemp -d)
PERFORMANCE_PROOF_DIR=$(mktemp -d)
OPSPILOT_M7_TARGET=$(mktemp -d)
chmod 0755 "$PERFORMANCE_POLICY_DIR" "$PERFORMANCE_PROOF_DIR" "$OPSPILOT_M7_TARGET"
chmod 0755 "$OPSPILOT_M2_FIXTURES"
chmod 0755 "$OPSPILOT_EXEC_FIXTURES"
chmod 0755 "$OPSPILOT_M6_FIXTURES"
chmod 0755 "$OPSPILOT_M8_FIXTURES"
export POSTGRES_PASSWORD OPSPILOT_TEST_ADMIN_PASSWORD
POSTGRES_PASSWORD=$(openssl rand -hex 24)
OPSPILOT_TEST_ADMIN_PASSWORD=$(openssl rand -hex 24)
tool="$OPSPILOT_M2_FIXTURES/k3d"
cluster="opspilot-m2"
node="k3d-opspilot-m2-server-0"
cleanup() {
  local result=$?
  if [[ $result -ne 0 ]]; then
    docker compose logs --tail=25 api connector_worker agent_worker performance_runner performance_controller m7-target m8-provider || true
    if [[ -n "${OPSPILOT_RELEASE_PRIVATE:-}" ]]; then
      docker compose logs --tail=25 alertmanager executor restore_api || true
    fi
  fi
  if [[ -x "$tool" ]]; then
    KUBECONFIG="$OPSPILOT_M2_FIXTURES/kubeconfig" "$tool" cluster delete "$cluster" || true
  fi
  docker compose down --volumes --remove-orphans
  rm -f -- "$OPSPILOT_EXEC_FIXTURES"/{policy.json,executor,kube-ca.crt,password}
  rm -f -- "$OPSPILOT_M2_FIXTURES"/{cache-ca.crt,cache-cdn}
  rm -f -- "$OPSPILOT_M6_FIXTURES"/{ca.crt,server.key,token}
  rm -f -- "$OPSPILOT_M2_FIXTURES"/{m8-ca.crt,m8-aws,m8-github,m8-waf}
  rm -f -- "$OPSPILOT_M8_FIXTURES"/{tls.crt,tls.key,aws,session,github,waf}
  if [[ "${1:-}" == '--release-only' ]]; then
    local env
    env=$(python3 -c 'import json,sys,uuid; print(uuid.UUID(json.load(open(sys.argv[1]))["environment"]))' "$OPSPILOT_M2_FIXTURES/test-state.json" 2>/dev/null) || env=''
    if [[ -n "$env" && -d "$OPSPILOT_M2_FIXTURES/alertmanager/$env" ]]; then
      rm -f -- "$OPSPILOT_M2_FIXTURES/alertmanager/$env/release"
      rmdir -- "$OPSPILOT_M2_FIXTURES/alertmanager/$env"
      rmdir -- "$OPSPILOT_M2_FIXTURES/alertmanager"
    fi
    case "${OPSPILOT_RELEASE_PRIVATE:-}" in
      /tmp/opspilot-release.*)
        gpgconf --homedir "$OPSPILOT_RELEASE_PRIVATE/gnupg" --kill all || true
        rm -rf -- "$OPSPILOT_RELEASE_PRIVATE" ;;
      *) echo 'Unexpected disposable release directory'; return 1 ;;
    esac
  fi
  rm -f -- "$OPSPILOT_M2_FIXTURES"/{k3d,kubeconfig,kube-ca.crt,kube,kube-next,kube-invalid,policy.json,policy.tmp,test-state.json,restart-state.json,restart-marker}
  rm -f -- "$PERFORMANCE_POLICY_DIR"/{ca.crt,targets.json,next.json}
  rm -f -- "$PERFORMANCE_PROOF_DIR/proof" "$OPSPILOT_M7_TARGET"/{tls.crt,tls.key,proof}
  rmdir -- "$OPSPILOT_M2_FIXTURES"
  rmdir -- "$OPSPILOT_EXEC_FIXTURES"
  rmdir -- "$OPSPILOT_M6_FIXTURES"
  rmdir -- "$OPSPILOT_M8_FIXTURES"
  rmdir -- "$PERFORMANCE_POLICY_DIR" "$PERFORMANCE_PROOF_DIR" "$OPSPILOT_M7_TARGET"
  if [[ "${1:-}" == '--release-only' ]]; then
    test -z "$(docker ps -aq --filter label=com.docker.compose.project=opspilot-m2-ci)"
    test -z "$(docker volume ls -q --filter label=com.docker.compose.project=opspilot-m2-ci)"
    test -z "$(docker network ls -q --filter label=com.docker.compose.project=opspilot-m2-ci)"
    test -z "$(docker ps -aq --filter label=k3d.cluster=opspilot-m2)"
  fi
}
trap 'cleanup "${1:-}"' EXIT
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=m7-target' \
  -addext 'subjectAltName=DNS:m7-target' \
  -keyout "$OPSPILOT_M7_TARGET/tls.key" -out "$OPSPILOT_M7_TARGET/tls.crt" >/dev/null 2>&1
chmod 0644 "$OPSPILOT_M7_TARGET/tls.key"
printf '%s' "$(openssl rand -hex 24)" > "$PERFORMANCE_PROOF_DIR/proof"
cp "$PERFORMANCE_PROOF_DIR/proof" "$OPSPILOT_M7_TARGET/proof"
cp "$OPSPILOT_M7_TARGET/tls.crt" "$PERFORMANCE_POLICY_DIR/ca.crt"
printf '[]' > "$PERFORMANCE_POLICY_DIR/targets.json"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=m6-telemetry' \
  -addext 'subjectAltName=DNS:m6-telemetry' \
  -keyout "$OPSPILOT_M6_FIXTURES/server.key" -out "$OPSPILOT_M6_FIXTURES/ca.crt" >/dev/null 2>&1
openssl rand -hex 24 > "$OPSPILOT_M6_FIXTURES/token"
chmod 0644 "$OPSPILOT_M6_FIXTURES"/{server.key,token}
cp "$OPSPILOT_M6_FIXTURES/ca.crt" "$OPSPILOT_M2_FIXTURES/cache-ca.crt"
cp "$OPSPILOT_M6_FIXTURES/token" "$OPSPILOT_M2_FIXTURES/cache-cdn"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=m8-provider' \
  -addext 'subjectAltName=DNS:m8-provider' \
  -keyout "$OPSPILOT_M8_FIXTURES/tls.key" -out "$OPSPILOT_M8_FIXTURES/tls.crt" >/dev/null 2>&1
openssl rand -hex 24 > "$OPSPILOT_M8_FIXTURES/waf"
openssl rand -hex 24 > "$OPSPILOT_M8_FIXTURES/github"
python3 - "$OPSPILOT_M8_FIXTURES" <<'PY'
import json
import secrets
import sys
from pathlib import Path

root = Path(sys.argv[1])
for name in ("aws", "session"):
    values = {
        "access_key_id": "FIXTURE" + secrets.token_hex(8).upper(),
        "secret_access_key": secrets.token_hex(24),
    }
    if name == "session":
        values["session_token"] = secrets.token_hex(24)
    (root / name).write_text(json.dumps(values, separators=(",", ":")))
PY
chmod 0644 "$OPSPILOT_M8_FIXTURES"/{tls.key,aws,session,github,waf}
cp "$OPSPILOT_M8_FIXTURES/tls.crt" "$OPSPILOT_M2_FIXTURES/m8-ca.crt"
for ref in aws github waf; do
  cp "$OPSPILOT_M8_FIXTURES/$ref" "$OPSPILOT_M2_FIXTURES/m8-$ref"
done
if [[ -n "${OPSPILOT_K3D_BINARY:-}" ]]; then
  cp -- "$OPSPILOT_K3D_BINARY" "$tool"
else
  curl -fsSL --connect-timeout 10 --max-time 90 --retry 3 \
    https://github.com/k3d-io/k3d/releases/download/v5.9.0/k3d-linux-amd64 -o "$tool"
fi
echo "06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0  $tool" | sha256sum -c
chmod 0700 "$tool"
docker compose config --quiet
docker compose up --build --wait --wait-timeout 120 web connector_worker incident_relay agent_worker verification_worker m2-prometheus m2-loki m6-redis m6-telemetry m8-provider
docker compose run --rm migrate alembic check
export OPSPILOT_M2_CIDR
OPSPILOT_M2_CIDR=$(docker network inspect --format '{{(index .IPAM.Config 0).Subnet}}' opspilot-m2-providers)
KUBECONFIG="$OPSPILOT_M2_FIXTURES/kubeconfig" timeout 240s "$tool" cluster create "$cluster" \
  --network opspilot-m2-providers --api-port 127.0.0.1:16443 --wait --timeout 180s \
  --kubeconfig-update-default=false --kubeconfig-switch-context=false \
  --image rancher/k3s:v1.35.2-k3s1@sha256:c3184157c3048112bab0c3e17405991da486cb3413511eba23f7650efd70776b \
  --k3s-arg "--tls-san=$node@server:0" \
  --k3s-arg "--disable=traefik,servicelb,metrics-server@server:0"
"$tool" kubeconfig get "$cluster" > "$OPSPILOT_M2_FIXTURES/kubeconfig"
chmod 0600 "$OPSPILOT_M2_FIXTURES/kubeconfig"
api_ready=false
for _ in {1..30}; do
  if docker exec "$node" kubectl --request-timeout=3s get --raw=/readyz >/dev/null 2>&1 &&
      docker exec "$node" kubectl --request-timeout=3s get --raw=/openapi/v2 >/dev/null 2>&1; then
    api_ready=true
    break
  fi
  sleep 1
done
if [[ "$api_ready" != true ]]; then
  echo 'The disposable Kubernetes API did not serve its readiness and OpenAPI endpoints.'
  exit 1
fi
docker exec -i "$node" kubectl apply -f - < tests/fixtures/providers/kubernetes.yml
docker exec -i "$node" kubectl apply -f - < tests/fixtures/providers/restart.yaml
if ! docker exec "$node" kubectl -n demo-a wait pod/agent-fixture --for=condition=Ready --timeout=110s; then
  docker exec "$node" kubectl -n demo-a describe pod/agent-fixture
  exit 1
fi
docker exec "$node" kubectl -n demo-a rollout status deployment/restart-fixture --timeout=90s
if [[ "${1:-}" == '--helm-only' ]]; then
  bash tests/smoke/helm-local.sh "$tool" "$cluster" "$node" "$OPSPILOT_M2_FIXTURES/kubeconfig"
  exit
fi
docker exec "$node" cat /var/lib/rancher/k3s/server/tls/server-ca.crt > "$OPSPILOT_M2_FIXTURES/kube-ca.crt"
docker exec "$node" kubectl -n demo-a create token opspilot-reader --duration=15m > "$OPSPILOT_M2_FIXTURES/kube"
docker exec "$node" kubectl -n demo-a create token opspilot-reader --duration=20m > "$OPSPILOT_M2_FIXTURES/kube-next"
printf '%s\n' 'synthetic-invalid-credential' > "$OPSPILOT_M2_FIXTURES/kube-invalid"
chmod 0644 "$OPSPILOT_M2_FIXTURES"/{kube-ca.crt,kube,kube-next,kube-invalid}
cp "$OPSPILOT_M2_FIXTURES/kube-ca.crt" "$OPSPILOT_EXEC_FIXTURES/kube-ca.crt"
docker exec "$node" kubectl -n demo-a create token opspilot-restart --duration=20m > "$OPSPILOT_EXEC_FIXTURES/executor"
chmod 0644 "$OPSPILOT_EXEC_FIXTURES"/{executor,kube-ca.crt}
docker compose exec -T api python - < tests/smoke/seed_providers.py
printf '%s\n' "$OPSPILOT_TEST_ADMIN_PASSWORD" | docker compose run --rm -T migrate \
  python -m opspilot.modules.identity.bootstrap --workspace 'Providers CI' --email m1-admin@example.com --password-stdin
python3 tests/smoke/connectors.py
if [[ "${1:-}" == '--release-only' ]]; then
  bash tests/smoke/release-stack.sh "$node"
  exit
fi
if [[ "${1:-}" == '--security-only' ]]; then
  python3 tests/smoke/security.py
  exit
fi
m7_checks() {
  docker compose up --build -d performance_controller performance_runner m7-target
  docker exec -i "$node" kubectl apply -f - < tests/fixtures/providers/performance-hpa.yml
  docker exec "$node" kubectl -n demo-a rollout status deployment/m7-scale --timeout=90s
  export OPSPILOT_M7_DEPLOY_UID OPSPILOT_M7_HPA_UID
  OPSPILOT_M7_DEPLOY_UID=$(docker exec "$node" kubectl -n demo-a get deployment m7-scale -o 'jsonpath={.metadata.uid}')
  OPSPILOT_M7_HPA_UID=$(docker exec "$node" kubectl -n demo-a get hpa m7-scale -o 'jsonpath={.metadata.uid}')
  for _ in {1..12}; do
    if docker compose exec -T performance_runner test -S /runner-control/runner.sock; then
      break
    fi
    sleep 1
  done
  python3 tests/smoke/performance.py
  if docker compose logs --no-color m7-target | grep -F 'GET /forbidden '; then
    echo 'The runner followed an unauthorized redirect.'
    exit 1
  fi
}
if [[ "${1:-}" == '--performance-only' ]]; then
  m7_checks
  exit
fi
python3 tests/smoke/agents.py providers
python3 tests/smoke/remediation.py prepare
docker exec "$node" kubectl -n demo-a annotate deployment/restart-fixture fixture.opspilot.io/revision=changed
if docker exec "$node" kubectl -n demo-a --as=system:serviceaccount:demo-a:opspilot-restart \
    patch deployment/restart-fixture --dry-run=server --type=merge -p '{"spec":{"replicas":2}}'; then
  echo 'Admission allowed a deployment change outside the restart annotation.'
  exit 1
fi
docker compose up -d executor
python3 tests/smoke/remediation.py confirm
actual_marker=$(docker exec "$node" kubectl -n demo-a get deployment restart-fixture \
  -o 'jsonpath={.spec.template.metadata.annotations.opspilot\.io/restart-id}')
[[ "$actual_marker" == "$(cat "$OPSPILOT_M2_FIXTURES/restart-marker")" ]]
[[ "$(docker exec "$node" kubectl -n demo-a get deployment restart-fixture \
  -o 'jsonpath={.spec.template.metadata.annotations.fixture\.opspilot\.io/preserve}')" == 'true' ]]
bash tests/smoke/helm-local.sh "$tool" "$cluster" "$node" "$OPSPILOT_M2_FIXTURES/kubeconfig"
# Reconstruct the persisted state before a lost acknowledgement on this disposable database.
# The Kubernetes mutation and marker above already happened. The watchdog must not repeat it.
generation=$(docker exec "$node" kubectl -n demo-a get deployment restart-fixture -o 'jsonpath={.metadata.generation}')
docker compose exec -T postgres sh -c \
  'psql -v ON_ERROR_STOP=1 -v action_id="$1" -U "$POSTGRES_USER" -d "$POSTGRES_DB"' sh "$actual_marker" <<'SQL'
BEGIN;
UPDATE incidents SET status = 'REMEDIATING', closed_at = NULL, close_reason = NULL
WHERE id = (SELECT incident_id FROM action_proposals WHERE id = :'action_id'::uuid);
UPDATE action_proposals SET status = 'EXECUTING' WHERE id = :'action_id'::uuid;
UPDATE action_executions SET status = 'EXECUTING', result = NULL, finished_at = NULL
WHERE proposal_id = :'action_id'::uuid;
UPDATE jobs SET state = 'RUNNING', lease_until = now() - interval '1 second'
WHERE id = :'action_id'::uuid AND kind = 'EXECUTE_RESTART';
COMMIT;
SQL
python3 tests/smoke/remediation.py reconcile-crash
[[ "$(docker exec "$node" kubectl -n demo-a get deployment restart-fixture -o 'jsonpath={.metadata.generation}')" == "$generation" ]]
# Advance the fixture clock for the earlier action after verifying the real cooldown above.
docker compose exec -T postgres sh -c \
  'psql -v ON_ERROR_STOP=1 -v action_id="$1" -U "$POSTGRES_USER" -d "$POSTGRES_DB"' sh "$actual_marker" <<'SQL'
UPDATE action_executions SET started_at = now() - interval '11 minutes'
WHERE proposal_id = :'action_id'::uuid AND status = 'UNKNOWN';
SQL
python3 tests/smoke/remediation.py confirm-symptom
# Generate a few reads in the disposable cache, then wait for its exporter scrape.
if ! docker compose exec -T m6-redis redis-cli --user telemetry -a fixture GET m6-present 2>&1 | grep -q NOPERM; then
  echo 'The telemetry user was not restricted from reading keys.'
  exit 1
fi
docker compose exec -T m6-redis redis-cli SET m6-present example >/dev/null
docker compose exec -T m6-redis redis-cli MGET m6-present m6-present m6-present m6-missing >/dev/null
sleep 7
python3 tests/smoke/cache_analytics.py
snapshots=$(docker compose exec -T postgres sh -c \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At' <<'SQL'
SELECT count(DISTINCT integration_id) FROM analytics_snapshots WHERE kind = 'CACHE';
SQL
)
[[ "$snapshots" == '2' ]]
m7_checks
python3 tests/smoke/security.py
docker exec "$node" kubectl -n demo-a delete deployment sample
python3 tests/smoke/connectors.py --after-delete
docker compose stop connector_worker
python3 tests/smoke/connectors.py --revoke
audit_counts=$(docker compose exec -T postgres sh -c \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At' <<'SQL'
SELECT count(*) FILTER (WHERE operation = 'UPDATE_CONNECTOR'),
       count(*) FILTER (WHERE operation = 'REVOKE_CONNECTOR'),
       count(*) FILTER (WHERE actor_id IS NULL OR environment_id IS NULL
                         OR request_id = '' OR metadata != '{}'::jsonb)
FROM audit_logs
WHERE operation IN ('UPDATE_CONNECTOR', 'REVOKE_CONNECTOR');
SQL
)
[[ "$audit_counts" == '1|1|0' ]]
echo 'TC-38: verified rotation and revocation audit rows contain only scoped metadata'
