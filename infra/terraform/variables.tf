variable "project_name" {
  description = "Short slug prefix used for Azure resource naming."
  type        = string
  default     = "contractops"
}

variable "environment" {
  description = "Target deployment environment (dev, staging, prod)."
  type        = string
  default     = "prod"
}

variable "location" {
  description = "Azure region for all ContractOps AI resources."
  type        = string
  default     = "westeurope"
}

variable "postgres_admin_login" {
  description = "PostgreSQL Flexible Server administrator username."
  type        = string
  default     = "contractops_admin"
}

variable "postgres_admin_password" {
  description = "PostgreSQL Flexible Server administrator password (supply via TF_VAR or Key Vault)."
  type        = string
  sensitive   = true
  default     = "ChangeMeInProd-32Chars-Secret!"
}

variable "api_container_image" {
  description = "Container image reference for the FastAPI and Celery services."
  type        = string
  default     = "ghcr.io/dawidbera/contract-ops-ai-backend:latest"
}

variable "web_container_image" {
  description = "Container image reference for the Next.js frontend service."
  type        = string
  default     = "ghcr.io/dawidbera/contract-ops-ai-frontend:latest"
}
