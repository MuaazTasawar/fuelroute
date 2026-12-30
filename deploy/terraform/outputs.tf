output "address" {
  description = "Public IPv4 address"
  value       = aws_eip.server.public_ip
}

output "host_name" {
  description = "A name that resolves to the address, used when there is no domain"
  value       = "${replace(aws_eip.server.public_ip, ".", "-")}.sslip.io"
}
