# One EC2 host runs the same docker-compose stack as a laptop (Postgres+pgvector, Redis,
# API, web, Caddy). Ubuntu 24.04 ships the SSM agent, so no SSH key is ever created.

data "aws_ssm_parameter" "ubuntu_ami" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

resource "aws_eip" "this" {
  domain = "vpc"
  tags   = { Name = var.project }
}

locals {
  domain      = var.domain != "" ? var.domain : "${replace(aws_eip.this.public_ip, ".", "-")}.sslip.io"
  app_dir     = "/opt/${var.project}"
  ssm_prefix  = "/${var.project}"
  registry    = "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.region}.amazonaws.com"
  bucket_name = "${var.project}-${data.aws_caller_identity.current.account_id}-${var.region}"
  log_group   = "/${var.project}"
}

resource "aws_instance" "app" {
  ami                    = data.aws_ssm_parameter.ubuntu_ami.value
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.web.id]
  iam_instance_profile   = aws_iam_instance_profile.app.name

  # IMDSv2 only, and a hop limit of 1 so containers can't reach the instance role.
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
    http_endpoint               = "enabled"
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_gb
    encrypted             = true
    delete_on_termination = true
    tags                  = { Name = "${var.project}-root", Project = var.project, Backup = "daily" }
  }

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    app_dir = local.app_dir
    project = var.project
    region  = var.region
    bucket  = local.bucket_name
  })
  user_data_replace_on_change = false

  tags = { Name = var.project }

  lifecycle {
    # A newer AMI must not silently replace the host (and its data volume).
    ignore_changes = [ami]
  }
}

resource "aws_eip_association" "this" {
  instance_id   = aws_instance.app.id
  allocation_id = aws_eip.this.id
}
