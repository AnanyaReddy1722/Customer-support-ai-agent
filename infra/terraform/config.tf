# Runtime configuration lives in SSM Parameter Store under /<project>/. On every deploy the
# host renders .env from these (SecureStrings decrypted with the instance role) plus the
# non-secret defaults committed in infra/deploy/env.production.
#
# The OpenAI key is NOT passed through Terraform (it would land in state). Terraform creates
# a placeholder; set the real value once:
#   aws ssm put-parameter --name /support-agent/OPENAI_API_KEY --type SecureString \
#     --overwrite --value 'sk-...'

resource "random_password" "postgres" {
  length  = 32
  special = false # embedded in DATABASE_URL
}

resource "random_password" "redis" {
  length  = 32
  special = false # embedded in REDIS_URL
}

resource "aws_ssm_parameter" "openai_api_key" {
  name        = "${local.ssm_prefix}/OPENAI_API_KEY"
  description = "OpenAI API key (set out-of-band; Terraform never sees the real value)"
  type        = "SecureString"
  value       = "set-me"

  lifecycle {
    ignore_changes = [value]
  }
}

resource "aws_ssm_parameter" "postgres_password" {
  name  = "${local.ssm_prefix}/POSTGRES_PASSWORD"
  type  = "SecureString"
  value = random_password.postgres.result
}

resource "aws_ssm_parameter" "redis_password" {
  name  = "${local.ssm_prefix}/REDIS_PASSWORD"
  type  = "SecureString"
  value = random_password.redis.result
}

resource "aws_ssm_parameter" "plain" {
  for_each = {
    DOMAIN         = local.domain
    ACME_EMAIL     = var.acme_email
    AWS_REGION     = var.region
    IMAGE_REGISTRY = local.registry
  }
  name  = "${local.ssm_prefix}/${each.key}"
  type  = "String"
  value = each.value
}
