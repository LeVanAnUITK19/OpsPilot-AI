#!/usr/bin/env bash
set -euo pipefail

[[ "$1" == 'k3d-opspilot-m2-server-0' ]]
[[ "${COMPOSE_PROJECT_NAME:-}" == 'opspilot-m2-ci' ]]
[[ "${OPSPILOT_RELEASE_PRIVATE:-}" == /tmp/opspilot-release.* ]]
[[ "${OPSPILOT_TEST_ORIGIN:-}" == 'http://127.0.0.1:18082' ]]
node=$1

python3 tests/smoke/release.py prepare
docker compose up -d --no-deps alertmanager executor
docker compose exec -T api python - --release < tests/smoke/seed_alertmanager.py
python3 tests/smoke/release.py exercise
actual=$(docker exec "$node" kubectl -n demo-a get deployment restart-fixture \
  -o 'jsonpath={.spec.template.metadata.annotations.opspilot\.io/restart-id}')
expected=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["action"])' "$OPSPILOT_RELEASE_PRIVATE/state.json")
[[ "$actual" == "$expected" ]]
docker compose stop alertmanager
python3 tests/smoke/release.py benchmark
[[ "$(docker network inspect --format '{{.Internal}}' opspilot-m2-ci_release_benchmark)" == 'true' ]]
docker compose run --rm --no-deps -T release_benchmark > "$OPSPILOT_RELEASE_OUTPUT/benchmark.json"
python3 - "$OPSPILOT_RELEASE_OUTPUT" <<'PY'
import json
import subprocess
import sys
from pathlib import Path

output = Path(sys.argv[1])
benchmark = json.loads((output / "benchmark.json").read_text())
assert benchmark["concurrent_sessions"] == 20
assert benchmark["requests"] == benchmark["responses_200"] == 240
assert benchmark["duration_ms"]["p(95)"] > 0
def run(*args):
    return subprocess.check_output(args, text=True).strip()
(output / "environment.json").write_text(json.dumps({
    "commit": run("git", "rev-parse", "HEAD"),
    "working_tree_clean": not bool(run("git", "status", "--porcelain")),
    "docker": run("docker", "version", "--format", "{{.Server.Version}}"),
    "compose": run("docker", "compose", "version", "--short"),
    "host": run("docker", "info", "--format", "{{.OperatingSystem}}"),
    "logical_cpus": int(run("docker", "info", "--format", "{{.NCPU}}")),
    "memory_bytes": int(run("docker", "info", "--format", "{{.MemTotal}}")),
}, indent=2) + "\n", encoding="utf-8")
print(f"API benchmark: p95 {benchmark['duration_ms']['p(95)']:.2f} ms, 240 of 240 HTTP 200")
PY
bash tests/smoke/release-restore.sh
docker compose exec -T api python - < tests/smoke/release_eval.py > "$OPSPILOT_RELEASE_OUTPUT/evaluation.json"
export OPSPILOT_BASE_URL="$OPSPILOT_TEST_ORIGIN"
export OPSPILOT_RELEASE_STATE="$OPSPILOT_RELEASE_PRIVATE/state.json"
(cd apps/web && node node_modules/playwright/cli.js test release.spec.ts --workers=1 \
  --output=test-results/release-playwright)
printf 'M9 release evidence saved to %s\n' "$OPSPILOT_RELEASE_OUTPUT"
