#!/usr/bin/env bash
# Deploy one release on the EC2 host. Invoked by SSM Run Command (from CI or
# push-and-deploy.sh) from inside an unpacked release bundle:
#   /opt/support-agent/releases/<tag>/infra/deploy/deploy.sh <tag>
#
# 1. render .env from SSM Parameter Store + env.production
# 2. pull images from ECR, `compose up` (migrate → ingest → api/web/caddy)
# 3. wait for the API health check; on failure roll back to the previous release
# 4. point /opt/support-agent/current at the new release and prune old ones
set -euo pipefail
export PATH="$PATH:/snap/bin:/usr/local/bin"
# shellcheck source=/dev/null
[ -f /etc/profile.d/support-agent.sh ] && . /etc/profile.d/support-agent.sh

TAG="${1:?usage: deploy.sh <image-tag>}"
PROJECT="${PROJECT:-support-agent}"
APP_DIR="${SUPPORT_AGENT_DIR:-/opt/$PROJECT}"
REGION="${AWS_REGION:?AWS_REGION not set}"
RELEASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
HEALTH_TIMEOUT_S=240

log() { echo "[deploy $(date -u +%H:%M:%S)] $*"; }

render_env() {
  local out="$RELEASE_DIR/.env" params
  params="$(aws ssm get-parameters-by-path --region "$REGION" --path "/$PROJECT/" \
    --with-decryption --query 'Parameters[].[Name,Value]' --output text)"
  umask 077
  {
    grep -v '^\s*#' "$RELEASE_DIR/infra/deploy/env.production" | grep -v '^\s*$'
    while IFS=$'\t' read -r name value; do
      [ -n "$name" ] && printf '%s=%s\n' "${name##*/}" "$value"
    done <<< "$params"
    echo "IMAGE_TAG=$TAG"
  } > "$out.tmp"
  set -a
  # shellcheck source=/dev/null
  . "$out.tmp"
  set +a
  if [ -z "${OPENAI_API_KEY:-}" ] || [ "$OPENAI_API_KEY" = "set-me" ]; then
    rm -f "$out.tmp"
    echo "OPENAI_API_KEY is not set in SSM (/$PROJECT/OPENAI_API_KEY)." >&2
    exit 2
  fi
  {
    echo "DATABASE_URL=postgresql://$POSTGRES_USER:$POSTGRES_PASSWORD@postgres:5432/$POSTGRES_DB"
    echo "REDIS_URL=redis://:$REDIS_PASSWORD@redis:6379/0"
  } >> "$out.tmp"
  mv "$out.tmp" "$out"
}

api_health() {
  docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' \
    "$PROJECT-api-1" 2>/dev/null || echo missing
}

wait_healthy() {
  local waited=0 status
  while [ "$waited" -lt "$HEALTH_TIMEOUT_S" ]; do
    status="$(api_health)"
    if [ "$status" = "healthy" ]; then return 0; fi
    # migrate is a one-shot: if it failed, the API will never start.
    if [ "$(docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$PROJECT-migrate-1" 2>/dev/null)" \
         = "exited 1" ]; then
      log "migrate failed"; return 1
    fi
    sleep 5; waited=$((waited + 5))
  done
  log "api not healthy after ${HEALTH_TIMEOUT_S}s (last status: $status)"
  return 1
}

compose_up() {  # $1 = release dir
  (cd "$1" && "${COMPOSE[@]}" up -d --no-build --remove-orphans)
}

# ── main ──────────────────────────────────────────────────────────────────────────────
cd "$RELEASE_DIR"
log "release $TAG in $RELEASE_DIR"
render_env

log "logging in to $IMAGE_REGISTRY"
aws ecr get-login-password --region "$REGION" \
  | docker login --username AWS --password-stdin "$IMAGE_REGISTRY" >/dev/null

log "pulling images"
"${COMPOSE[@]}" pull --quiet

PREVIOUS="$(readlink -f "$APP_DIR/current" 2>/dev/null || true)"
log "starting (previous release: ${PREVIOUS:-none})"
compose_up "$RELEASE_DIR"

if ! wait_healthy; then
  "${COMPOSE[@]}" logs --no-color --tail 60 migrate api || true
  if [ -n "$PREVIOUS" ] && [ "$PREVIOUS" != "$RELEASE_DIR" ] && [ -d "$PREVIOUS" ]; then
    log "ROLLING BACK to $PREVIOUS"
    compose_up "$PREVIOUS"
    wait_healthy && log "rollback healthy" || log "rollback ALSO unhealthy — manual action needed"
  fi
  exit 1
fi

ln -sfn "$RELEASE_DIR" "$APP_DIR/current.tmp" && mv -Tf "$APP_DIR/current.tmp" "$APP_DIR/current"
log "api healthy; current -> $TAG"

# Public check through Caddy + TLS. A brand-new host may still be getting its certificate,
# so this only warns (the release itself is healthy).
https_ok=false
for _ in $(seq 1 12); do
  if curl -fsS --max-time 5 --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/healthz" >/dev/null; then
    https_ok=true; break
  fi
  sleep 5
done
if $https_ok; then
  log "https://$DOMAIN/healthz OK"
else
  log "WARNING: HTTPS check failed (certificate still issuing, or DNS not pointing here)"
fi

# Keep the 5 newest releases on disk; images stay pullable from ECR for older rollbacks.
ls -1dt "$APP_DIR"/releases/*/ 2>/dev/null | tail -n +6 | xargs -r rm -rf
docker image prune -af --filter "until=72h" >/dev/null || true
log "done"
