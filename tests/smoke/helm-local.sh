#!/usr/bin/env bash
set -euo pipefail
tool=$1
cluster=$2
node=$3
export KUBECONFIG=$4
namespace=opspilot
chart=deploy/helm/opspilot

test -s "$KUBECONFIG"
helm version --short
helm lint "$chart"
helm template opspilot "$chart" --namespace "$namespace" >/dev/null

# The caller owns this disposable cluster. Keep all Helm objects inside it.
# Use the already-pulled fixture image for the local-path storage helper.
docker exec "$node" kubectl -n kube-system get configmap local-path-config -o json |
  python3 -c '
import json, sys
field = "helperPod.yaml"
template = json.load(sys.stdin)["data"][field]
source = "rancher/mirrored-library-busybox:1.37.0"
assert source in template
fixture = "busybox:1.37.0@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec"
print(json.dumps({"data": {field: template.replace(source, fixture)}}))
' |
  docker exec -i "$node" kubectl -n kube-system patch configmap local-path-config --type=merge --patch-file=/dev/stdin
docker exec "$node" kubectl -n kube-system rollout restart deployment/local-path-provisioner
docker exec "$node" kubectl -n kube-system rollout status deployment/local-path-provisioner --timeout=90s
docker exec "$node" kubectl create namespace "$namespace"
password_file="$OPSPILOT_EXEC_FIXTURES/password"
umask 077
printf '%s' "$(openssl rand -hex 24)" > "$password_file"
docker exec -i "$node" sh -c '
  umask 077
  password=$(mktemp)
  trap '\''rm -f -- "$password"'\'' EXIT
  cat > "$password"
  kubectl -n "$1" create secret generic opspilot-database --from-file=password="$password"
' sh "$namespace" < "$password_file"
rm -f -- "$password_file"
"$tool" image import -c "$cluster" opspilot-backend:m2 opspilot-web:m2 opspilot-postgres:m0
if ! helm upgrade --install opspilot "$chart" --namespace "$namespace" --wait --wait-for-jobs --timeout 4m; then
  docker exec "$node" kubectl -n "$namespace" get pods,jobs,pvc
  docker exec "$node" kubectl -n "$namespace" logs -l app=migrate --tail=20 || true
  docker exec "$node" kubectl -n "$namespace" logs deploy/postgres --tail=20 || true
  docker exec "$node" kubectl -n "$namespace" logs deploy/api -c wait-schema --tail=20 || true
  exit 1
fi
docker exec "$node" kubectl -n "$namespace" exec deploy/web -- \
  wget -qO- http://127.0.0.1:8080/api/v1/health/ready | grep -q '"status":"OK"'
docker exec "$node" kubectl -n "$namespace" exec deploy/api -- alembic current --check-heads
docker exec "$node" kubectl -n "$namespace" exec deploy/api -- alembic check
docker exec "$node" kubectl -n "$namespace" exec deploy/web -- \
  wget -qO- http://127.0.0.1:8080/ >/dev/null
echo 'Helm web and database-backed health checks passed'
# A direct web-to-PostgreSQL socket must fail, while API readiness above requires the DB.
postgres_ip=$(docker exec "$node" kubectl -n "$namespace" get svc postgres -o 'jsonpath={.spec.clusterIP}')
test -n "$postgres_ip"
if docker exec "$node" kubectl -n "$namespace" exec deploy/web -- nc -w 2 "$postgres_ip" 5432 </dev/null; then
  echo 'Unexpected web access to PostgreSQL.'
  exit 1
fi
helm uninstall opspilot --namespace "$namespace" --wait --timeout 90s
test -z "$(docker exec "$node" kubectl -n "$namespace" get deploy -o name)"
echo 'NFR10: Helm lint, install, health, migration, network isolation and uninstall passed'
