#!/usr/bin/env bash
# Restore Postgres from an S3 backup (destructive: replaces the current database).
#   sudo bash /opt/support-agent/current/infra/deploy/restore.sh latest --yes
#   sudo bash /opt/support-agent/current/infra/deploy/restore.sh backups/postgres/2026/11/28/support-....dump --yes
set -euo pipefail
export PATH="$PATH:/snap/bin:/usr/local/bin"
# shellcheck source=/dev/null
[ -f /etc/profile.d/support-agent.sh ] && . /etc/profile.d/support-agent.sh

PROJECT="${PROJECT:-support-agent}"
APP_DIR="${SUPPORT_AGENT_DIR:-/opt/$PROJECT}"
BUCKET="${SUPPORT_AGENT_BUCKET:?SUPPORT_AGENT_BUCKET not set}"
REGION="${AWS_REGION:?AWS_REGION not set}"
KEY="${1:?usage: restore.sh <s3-key|latest> --yes}"
[ "${2:-}" = "--yes" ] || { echo "Refusing without --yes (this replaces the database)." >&2; exit 2; }

if [ "$KEY" = "latest" ]; then
  KEY="$(aws s3api list-objects-v2 --region "$REGION" --bucket "$BUCKET" --prefix backups/postgres/ \
    --query 'sort_by(Contents,&LastModified)[-1].Key' --output text)"
fi
echo "restoring s3://$BUCKET/$KEY"

cd "$APP_DIR/current"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
"${COMPOSE[@]}" stop api web
aws s3 cp "s3://$BUCKET/$KEY" - --region "$REGION" \
  | "${COMPOSE[@]}" exec -T postgres \
      sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner'
"${COMPOSE[@]}" start api web
echo "restore complete"
