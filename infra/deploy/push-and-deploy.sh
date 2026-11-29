#!/usr/bin/env bash
# Build, push and deploy from a laptop (the same steps the GitHub Actions workflow runs).
# Needs: docker, aws CLI v2 with credentials, and an applied infra/terraform.
#   infra/deploy/push-and-deploy.sh            # tag = current git commit
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

tf() { terraform -chdir=infra/terraform output -raw "$1"; }
REGION="${AWS_REGION:-$(tf region)}"
INSTANCE_ID="${EC2_INSTANCE_ID:-$(tf instance_id)}"
BUCKET="${OPS_BUCKET:-$(tf ops_bucket)}"
REGISTRY="${ECR_REGISTRY:-$(tf ecr_registry)}"

TAG="$(git rev-parse --short=12 HEAD)"
if [ -n "$(git status --porcelain)" ]; then
  TAG="$TAG-dirty-$(date -u +%Y%m%d%H%M%S)"   # ECR tags are immutable
fi
echo "deploying $TAG → $INSTANCE_ID ($REGION)"

aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY"

image_exists() {
  aws ecr describe-images --region "$REGION" --repository-name "$1" --image-ids imageTag="$TAG" >/dev/null 2>&1
}
if ! image_exists support-api; then
  docker build -f apps/api/Dockerfile -t "$REGISTRY/support-api:$TAG" .
  docker push "$REGISTRY/support-api:$TAG"
fi
if ! image_exists support-web; then
  docker build --build-arg NEXT_PUBLIC_API_BASE= -t "$REGISTRY/support-web:$TAG" apps/web
  docker push "$REGISTRY/support-web:$TAG"
fi

# The release bundle: everything the host needs besides the images.
BUNDLE="$(mktemp -d)/release.tgz"
tar -czf "$BUNDLE" docker-compose.yml docker-compose.prod.yml infra/Caddyfile infra/deploy
aws s3 cp "$BUNDLE" "s3://$BUCKET/releases/$TAG.tgz" --region "$REGION" --only-show-errors

bash infra/deploy/ssm-deploy.sh "$REGION" "$INSTANCE_ID" "$BUCKET" "$TAG"
