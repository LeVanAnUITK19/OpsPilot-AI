#!/usr/bin/env bash
set -euo pipefail
export COMPOSE_FILE=deploy/compose/compose.yml:tests/fixtures/providers/compose.yml
export COMPOSE_PROJECT_NAME=opspilot-m2-ci
export WEB_PORT=18082
export OPSPILOT_TEST_ORIGIN=http://127.0.0.1:18082

if docker network inspect opspilot-m2-providers >/dev/null 2>&1 ||
    [[ -n "$(docker ps -aq --filter label=com.docker.compose.project=opspilot-m2-ci)" ]] ||
    [[ -n "$(docker ps -aq --filter label=k3d.cluster=opspilot-m2)" ]]; then
  echo 'The disposable M2 project name is already in use.'
  exit 1
fi

export OPSPILOT_M2_FIXTURES
OPSPILOT_M2_FIXTURES=$(mktemp -d)
chmod 0755 "$OPSPILOT_M2_FIXTURES"
export POSTGRES_PASSWORD OPSPILOT_TEST_ADMIN_PASSWORD
POSTGRES_PASSWORD=$(openssl rand -hex 24)
OPSPILOT_TEST_ADMIN_PASSWORD=$(openssl rand -hex 24)
tool="$OPSPILOT_M2_FIXTURES/k3d"
cluster="opspilot-m2"
node="k3d-opspilot-m2-server-0"
cleanup() {
  local result=$?
  if [[ $result -ne 0 ]]; then
    docker compose logs --tail=30 api connector_worker m2-loki m2-prometheus || true
  fi
  if [[ -x "$tool" ]]; then
    KUBECONFIG="$OPSPILOT_M2_FIXTURES/kubeconfig" "$tool" cluster delete "$cluster" || true
  fi
  docker compose down --volumes --remove-orphans
  rm -f -- "$OPSPILOT_M2_FIXTURES"/{k3d,kubeconfig,kube-ca.crt,kube,kube-next,kube-invalid,policy.json,policy.tmp,test-state.json}
  rmdir -- "$OPSPILOT_M2_FIXTURES"
}
trap cleanup EXIT
curl -fsSL --retry 3 https://github.com/k3d-io/k3d/releases/download/v5.9.0/k3d-linux-amd64 -o "$tool"
echo "06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0  $tool" | sha256sum -c
chmod 0700 "$tool"
docker compose config --quiet
docker compose up --build --wait --wait-timeout 120
docker compose run --rm migrate alembic check
export OPSPILOT_M2_CIDR
OPSPILOT_M2_CIDR=$(docker network inspect --format '{{(index .IPAM.Config 0).Subnet}}' opspilot-m2-providers)
KUBECONFIG="$OPSPILOT_M2_FIXTURES/kubeconfig" "$tool" cluster create "$cluster" \
  --network opspilot-m2-providers --api-port 127.0.0.1:16443 --wait --timeout 180s \
  --kubeconfig-update-default=false --kubeconfig-switch-context=false \
  --image rancher/k3s:v1.35.2-k3s1@sha256:c3184157c3048112bab0c3e17405991da486cb3413511eba23f7650efd70776b \
  --k3s-arg "--tls-san=$node@server:0" \
  --k3s-arg "--disable=traefik,servicelb,metrics-server,local-storage@server:0"
docker exec -i "$node" kubectl apply -f - < tests/fixtures/providers/kubernetes.yml
docker exec "$node" kubectl -n demo-a wait pod/agent-fixture --for=condition=Ready --timeout=110s
docker exec "$node" cat /var/lib/rancher/k3s/server/tls/server-ca.crt > "$OPSPILOT_M2_FIXTURES/kube-ca.crt"
docker exec "$node" kubectl -n demo-a create token opspilot-reader --duration=15m > "$OPSPILOT_M2_FIXTURES/kube"
docker exec "$node" kubectl -n demo-a create token opspilot-reader --duration=20m > "$OPSPILOT_M2_FIXTURES/kube-next"
printf '%s\n' 'synthetic-invalid-credential' > "$OPSPILOT_M2_FIXTURES/kube-invalid"
chmod 0644 "$OPSPILOT_M2_FIXTURES"/{kube-ca.crt,kube,kube-next,kube-invalid}
docker compose exec -T api python - < tests/smoke/seed_providers.py
printf '%s\n' "$OPSPILOT_TEST_ADMIN_PASSWORD" | docker compose run --rm -T migrate \
  python -m opspilot.modules.identity.bootstrap --workspace 'Providers CI' --email m1-admin@example.com --password-stdin
python3 tests/smoke/connectors.py
python3 tests/smoke/agents.py providers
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
