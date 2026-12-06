#!/usr/bin/env bash
# Server side of .github/workflows/deploy.yml — runs on the VM.
#
# Installed at ~/tally333/remote-deploy.sh and pinned as the *forced command*
# of the CI deploy key in ~/.ssh/authorized_keys, so that key can run this
# script and nothing else (no shell, no forwarding). The VM also hosts other
# apps, so CI must not hold a general-purpose login.
#
# Input:  a gzipped tarball of the commit's backend/, frontend/ and deploy/
#         on stdin; the commit SHA as the SSH command ("deploy <sha>").
# Effect: syncs the code into ~/tally333 (keeping the server-only .env and
#         service_account.json), runs DB migrations, rebuilds and restarts
#         the backend + frontend containers, and fails unless both come up
#         healthy.
#
# Because it's a forced command, editing this file in the repo does NOT
# change what runs — reinstall it on the server (see docs/DEPLOYMENT.md,
# "CI/CD: GitHub Actions → VM").
set -euo pipefail

APP_DIR="$HOME/tally333"
COMPOSE=(sudo docker compose -f "$APP_DIR/docker-compose.prod.yml")
BACKEND_HEALTH="http://127.0.0.1:8096/api/health"
FRONTEND_HEALTH="http://127.0.0.1:8095/"

log() { echo "[deploy $(date -u +%H:%M:%S)] $*"; }

# "deploy <40-hex sha>" — anything else is refused.
read -r verb sha _ <<<"${SSH_ORIGINAL_COMMAND:-}"
if [[ "$verb" != "deploy" || ! "$sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo "usage: deploy <commit-sha>  (tarball on stdin)" >&2
  exit 2
fi

# One deploy at a time, even if two CI runs overlap.
exec 9>"$APP_DIR/.deploy.lock"
flock -w 600 9 || { echo "another deploy is still running" >&2; exit 1; }

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
tar -xz -C "$stage"
for f in backend/Dockerfile frontend/Dockerfile deploy/docker-compose.prod.yml deploy/nginx.prod.conf; do
  [[ -f "$stage/$f" ]] || { echo "bundle is missing $f — refusing to deploy" >&2; exit 1; }
done
log "deploying $sha"

# Mirror the repo. Server-only files (.env, service_account.json) live at
# $APP_DIR's root, outside these directories, so --delete never touches them.
rsync -a --delete --exclude __pycache__ --exclude instance/ "$stage/backend/" "$APP_DIR/backend/"
rsync -a --delete --exclude node_modules --exclude dist "$stage/frontend/" "$APP_DIR/frontend/"
install -m 644 "$stage/deploy/docker-compose.prod.yml" "$APP_DIR/docker-compose.prod.yml"
install -m 644 "$stage/deploy/nginx.prod.conf" "$APP_DIR/nginx.prod.conf"

log "building images"
"${COMPOSE[@]}" build backend frontend

# Migrate with the NEW image before the new code starts serving, so it never
# queries a column that doesn't exist yet. A no-op when nothing is pending.
log "running database migrations"
# --entrypoint: the image's docker-entrypoint.sh always execs gunicorn and
# ignores its arguments, so without it this would start a second web server
# and wait forever instead of migrating. -T and </dev/null: no TTY/stdin, so
# nothing can block on input. The timeout fails the deploy rather than hanging.
timeout 300 "${COMPOSE[@]}" run --rm --no-deps -T --entrypoint flask backend --app wsgi db upgrade </dev/null

log "restarting containers"
"${COMPOSE[@]}" up -d --force-recreate backend frontend

wait_healthy() {
  local name="$1" url="$2"
  for _ in $(seq 1 30); do
    if curl -fsS -o /dev/null --max-time 5 "$url"; then log "$name healthy"; return 0; fi
    sleep 2
  done
  echo "$name did not become healthy at $url — recent logs:" >&2
  "${COMPOSE[@]}" logs --tail 60 "$name" >&2
  return 1
}
wait_healthy backend "$BACKEND_HEALTH"
wait_healthy frontend "$FRONTEND_HEALTH"

echo "$sha $(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$APP_DIR/DEPLOYED_SHA"
# The disk is small (~10 GB, shared with other apps): drop build cache and
# superseded image layers after every deploy.
sudo docker builder prune -af >/dev/null
sudo docker image prune -f >/dev/null
"${COMPOSE[@]}" ps --format '{{.Service}}\t{{.Status}}'
log "done — $(df -h / | awk 'NR==2 {print $5 " of disk used"}')"
