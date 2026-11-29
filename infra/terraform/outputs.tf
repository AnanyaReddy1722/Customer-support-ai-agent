output "url" {
  description = "Public HTTPS URL of the demo."
  value       = "https://${local.domain}"
}

output "region" {
  value = var.region
}

output "public_ip" {
  value = aws_eip.this.public_ip
}

output "instance_id" {
  value = aws_instance.app.id
}

output "ecr_registry" {
  value = local.registry
}

output "ops_bucket" {
  value = aws_s3_bucket.ops.bucket
}

output "deploy_role_arn" {
  description = "Set as the AWS_DEPLOY_ROLE_ARN repository variable in GitHub."
  value       = var.github_repo != "" ? aws_iam_role.deploy[0].arn : null
}

output "github_variables" {
  description = "Repository variables the deploy workflow reads (Settings → Variables → Actions)."
  value = {
    AWS_REGION          = var.region
    AWS_DEPLOY_ROLE_ARN = var.github_repo != "" ? aws_iam_role.deploy[0].arn : ""
    EC2_INSTANCE_ID     = aws_instance.app.id
    OPS_BUCKET          = aws_s3_bucket.ops.bucket
    ECR_REGISTRY        = local.registry
  }
}

output "next_steps" {
  value = <<-EOT
    1. Set the OpenAI key:
       aws ssm put-parameter --region ${var.region} --name ${local.ssm_prefix}/OPENAI_API_KEY --type SecureString --overwrite --value 'sk-...'
    2. Deploy: push to main (GitHub Actions), or from a laptop:
       infra/deploy/push-and-deploy.sh
    3. Open https://${local.domain}
    Shell on the host (no SSH): aws ssm start-session --target ${aws_instance.app.id}
  EOT
}
