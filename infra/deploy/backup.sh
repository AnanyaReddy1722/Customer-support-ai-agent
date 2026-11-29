#!/usr/bin/env bash
# Nightly logical backup: pg_dump (custom format) streamed straight to S3.
# Run by the support-agent-backup.timer systemd unit; safe to run by hand:
#   sudo bash /opt/support-agent/current/infra/deploy/backup.sh
set -euo pipefail
export PATH="$PATH:/snap/bin:/usr/local/bin"
# shellcheck source=/dev/null
[ -f /etc/profile.d/support-agent.sh ] && . /etc/profile.d/support-agent.sh

PROJECT="${PROJECT:-support-agent}"
APP_DIR="${SUPPORT_AGENT_DIR:-/opt/$PROJECT}"
BUCKET="${SUPPORT_AGENT_BUCKET:?SUPPORT_AGENT_BUCKET not set}"
REGION="${AWS_REGION:?AWS_REGION not set}"
KEY="backups/postgres/$(date -u +%Y/%m/%d)/support-$(date -u +%Y%m%dT%H%M%SZ).dump"

cd "$APP_DIR/current"
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --compress=6' \
  | aws s3 cp - "s3://$BUCKET/$KEY" --region "$REGION" --sse AES256 --only-show-errors

SIZE="$(aws s3api head-object --region "$REGION" --bucket "$BUCKET" --key "$KEY" \
  --query ContentLength --output text)"
if [ "${SIZE:-0}" -lt 1024 ]; then
  echo "backup suspiciously small ($SIZE bytes): s3://$BUCKET/$KEY" >&2
  exit 1
fi
echo "backup ok: s3://$BUCKET/$KEY ($SIZE bytes)"
