variable "region" {
  description = "AWS region."
  type        = string
  default     = "us-east-1"
}

variable "project" {
  description = "Name prefix for every resource; also the SSM parameter path (/<project>/...)."
  type        = string
  default     = "support-agent"
}

variable "instance_type" {
  description = "EC2 size. t3.small (2 vCPU, 2 GiB + 2 GiB swap) runs the whole stack for a demo."
  type        = string
  default     = "t3.small"
}

variable "root_volume_gb" {
  description = "Encrypted gp3 root volume; holds Docker volumes (Postgres, Redis, Caddy certs)."
  type        = number
  default     = 30
}

variable "domain" {
  description = "Public hostname. Leave empty to use <elastic-ip>.sslip.io (no DNS setup needed)."
  type        = string
  default     = ""
}

variable "acme_email" {
  description = "Email Let's Encrypt uses for certificate expiry notices."
  type        = string
}

variable "github_repo" {
  description = "owner/name of the GitHub repo allowed to deploy via OIDC. Empty = no CI role."
  type        = string
  default     = ""
}

variable "github_repo_ids" {
  description = "Numeric owner/repo ids, for repos whose OIDC subject is id-pinned (repo:owner@<id>/name@<id>). Shown in CloudTrail on a failed AssumeRoleWithWebIdentity."
  type = object({
    owner_id = string
    repo_id  = string
  })
  default = null
}

variable "create_github_oidc_provider" {
  description = "Set false if this AWS account already has the token.actions.githubusercontent.com provider."
  type        = bool
  default     = true
}

variable "alert_email" {
  description = "Optional email subscribed to CloudWatch alarms (confirm the subscription email)."
  type        = string
  default     = ""
}

variable "backup_retention_days" {
  description = "How long nightly Postgres dumps are kept in S3."
  type        = number
  default     = 30
}

variable "monthly_budget_usd" {
  description = "Monthly AWS spend (before credits) that triggers budget emails at 80% actual / 100% forecast."
  type        = number
  default     = 25
}
