variable "region" {
  description = "AWS region"
  type        = string
  default     = "eu-north-1"
}

variable "profile" {
  description = "AWS CLI profile. null uses the default credentials."
  type        = string
  default     = null
}

variable "instance_type" {
  description = "An x86-64 type with at least 2 GB of memory"
  type        = string
  default     = "t3.small"
}

variable "ssh_public_key" {
  description = "Public half of the key that may log in"
  type        = string
}

variable "ssh_from" {
  description = "The one address that may use SSH, as a /32"
  type        = string

  validation {
    condition     = can(cidrnetmask(var.ssh_from)) && endswith(var.ssh_from, "/32")
    error_message = "Give a single IPv4 address, such as 203.0.113.7/32."
  }
}
