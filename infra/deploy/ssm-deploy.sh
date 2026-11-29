#!/usr/bin/env bash
# Run deploy.sh for <tag> on the instance via SSM Run Command and stream the result.
# Shared by CI and push-and-deploy.sh.   ssm-deploy.sh <region> <instance-id> <bucket> <tag>
set -euo pipefail
REGION="$1" INSTANCE_ID="$2" BUCKET="$3" TAG="$4"
APP_DIR="/opt/support-agent"

read -r -d '' SCRIPT <<EOF || true
set -euo pipefail
export PATH=\$PATH:/snap/bin
D=$APP_DIR/releases/$TAG
mkdir -p \$D
aws s3 cp s3://$BUCKET/releases/$TAG.tgz /tmp/release-$TAG.tgz --region $REGION --only-show-errors
tar -xzf /tmp/release-$TAG.tgz -C \$D && rm -f /tmp/release-$TAG.tgz
bash \$D/infra/deploy/deploy.sh $TAG
EOF

PARAMS="$(python3 -c 'import json,sys; print(json.dumps({"commands": sys.stdin.read().splitlines(), "executionTimeout": ["900"]}))' <<< "$SCRIPT" 2>/dev/null \
  || python -c 'import json,sys; print(json.dumps({"commands": sys.stdin.read().splitlines(), "executionTimeout": ["900"]}))' <<< "$SCRIPT")"

CMD_ID="$(aws ssm send-command --region "$REGION" --instance-ids "$INSTANCE_ID" \
  --document-name AWS-RunShellScript --comment "deploy $TAG" \
  --parameters "$PARAMS" --query Command.CommandId --output text)"
echo "SSM command $CMD_ID"

STATUS=Pending
for _ in $(seq 1 180); do
  sleep 5
  STATUS="$(aws ssm get-command-invocation --region "$REGION" --command-id "$CMD_ID" \
    --instance-id "$INSTANCE_ID" --query Status --output text 2>/dev/null || echo Pending)"
  case "$STATUS" in Pending|InProgress|Delayed) continue ;; *) break ;; esac
done

aws ssm get-command-invocation --region "$REGION" --command-id "$CMD_ID" --instance-id "$INSTANCE_ID" \
  --query '[StandardOutputContent, StandardErrorContent]' --output text || true
echo "deploy status: $STATUS"
[ "$STATUS" = "Success" ]
