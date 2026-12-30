# One server that runs everything in Docker. The database holds only what the CSV files in this repository
# give it, so losing the server loses no data: running the deployment again rebuilds it.

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
}

resource "aws_key_pair" "deploy" {
  key_name   = "fuelroute"
  public_key = var.ssh_public_key
}

resource "aws_security_group" "server" {
  name        = "fuelroute"
  description = "Web traffic from anywhere, SSH from one address"
  vpc_id      = data.aws_vpc.default.id
}

resource "aws_vpc_security_group_ingress_rule" "web" {
  for_each = {
    http  = { port = 80, protocol = "tcp" } # certificate checks and the redirect to HTTPS
    https = { port = 443, protocol = "tcp" }
    http3 = { port = 443, protocol = "udp" }
  }

  security_group_id = aws_security_group.server.id
  description       = each.key
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = each.value.protocol
  from_port         = each.value.port
  to_port           = each.value.port
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  security_group_id = aws_security_group.server.id
  description       = "SSH"
  cidr_ipv4         = var.ssh_from
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.server.id
  description       = "Routing service, geocoder, updates"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

resource "aws_instance" "server" {
  ami                    = data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  subnet_id              = sort(data.aws_subnets.default.ids)[0]
  vpc_security_group_ids = [aws_security_group.server.id]
  key_name               = aws_key_pair.deploy.key_name
  user_data              = file("${path.module}/cloud-init.yml")

  # "unlimited", the default for t3, bills for bursts beyond the earned credits.
  credit_specification {
    cpu_credits = "standard"
  }

  # Version 2 only, and not reachable from a container.
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
  }

  tags        = { Name = "fuelroute" }
  volume_tags = { Name = "fuelroute", Project = "fuelroute" }

  lifecycle {
    # A newer image must not replace a running server. Ubuntu installs its own security updates.
    ignore_changes = [ami, user_data]
  }
}

# Keeps the address, and with it the host name and the certificate, when the server is stopped or replaced.
resource "aws_eip" "server" {
  domain   = "vpc"
  instance = aws_instance.server.id
  tags     = { Name = "fuelroute" }
}
