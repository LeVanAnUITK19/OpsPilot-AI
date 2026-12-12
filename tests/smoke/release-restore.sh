#!/usr/bin/env bash
set -euo pipefail

snapshot_sql='
SELECT json_build_object(
  $$users$$, (SELECT count(*) FROM users),
  $$grants$$, (SELECT count(*) FROM environment_grants),
  $$incidents$$, (SELECT count(*) FROM incidents),
  $$closed_incidents$$, (SELECT count(*) FROM incidents WHERE status = $$CLOSED$$),
  $$evidence$$, (SELECT count(*) FROM evidence),
  $$executions$$, (SELECT count(*) FROM action_executions),
  $$foreign_keys$$, (SELECT count(*) FROM pg_constraint WHERE contype = $$f$$),
  $$unvalidated_foreign_keys$$, (SELECT count(*) FROM pg_constraint WHERE contype = $$f$$ AND NOT convalidated),
  $$migration$$, (SELECT version_num FROM alembic_version)
);'
query() {
  docker compose exec -T postgres sh -c 'psql -X -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1"' sh "$1"
}

source_db=opspilot
target_db=opspilot_recovery
snapshot_counts=$(query "$source_db" <<< "$snapshot_sql")
seal="$OPSPILOT_RELEASE_PRIVATE/backup.gpg"
passphrase="$OPSPILOT_RELEASE_PRIVATE/backup-passphrase"
gnupg="$OPSPILOT_RELEASE_PRIVATE/gnupg"
mkdir -m 0700 "$gnupg"
umask 077
openssl rand -hex 32 > "$passphrase"
seal_options=(--homedir "$gnupg" --batch --pinentry-mode loopback --passphrase-file "$passphrase")
start=$(date +%s%N)
docker compose exec -T postgres sh -c \
  'pg_dump --format=custom --no-owner --no-privileges -U "$POSTGRES_USER" "$1"' sh "$source_db" |
  gpg "${seal_options[@]}" --cipher-algo AES256 --no-symkey-cache --symmetric --output "$seal"
python3 tests/smoke/release.py marker
failure=$(date +%s%N)
docker compose exec -T postgres sh -c \
  'createdb --template=template0 -U "$POSTGRES_USER" "$1"' sh "$target_db"
gpg "${seal_options[@]}" --no-symkey-cache --decrypt "$seal" |
  docker compose exec -T postgres sh -c \
    'pg_restore --single-transaction --exit-on-error --no-owner --no-privileges -U "$POSTGRES_USER" --dbname "$1"' sh "$target_db"
recovered_counts=$(query "$target_db" <<< "$snapshot_sql")
[[ "$snapshot_counts" == "$recovered_counts" ]]
docker compose up -d --no-deps --wait --wait-timeout 60 restore_api
docker compose cp tests/smoke/restore_probe.py restore_api:/tmp/restore_probe.py
docker compose exec -T restore_api python /tmp/restore_probe.py < "$OPSPILOT_RELEASE_PRIVATE/state.json"
finished=$(date +%s%N)
python3 - "$start" "$failure" "$finished" "$snapshot_counts" "$OPSPILOT_RELEASE_OUTPUT/restore.json" <<'PY'
import json
import sys
from pathlib import Path

start, failure, finished = map(int, sys.argv[1:4])
counts = json.loads(sys.argv[4])
rpo = (failure - start) / 1_000_000_000
rto = (finished - failure) / 1_000_000_000
assert counts["foreign_keys"] > 0 and counts["unvalidated_foreign_keys"] == 0
assert rpo <= 24 * 3600 and rto <= 2 * 3600
Path(sys.argv[5]).write_text(json.dumps({
    "rpo_upper_bound_seconds": round(rpo, 3),
    "rto_seconds": round(rto, 3),
    "archive": "OpenPGP AES-256",
    "post_snapshot_markers_missing": 1,
    "auth_and_scope_verified": True,
    "counts": counts,
}, indent=2) + "\n", encoding="utf-8")
print(f"E2E-24: restored fresh database, RPO bound {rpo:.3f}s, RTO {rto:.3f}s")
PY
