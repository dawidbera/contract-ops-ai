output "resource_group_name" {
  description = "Provisioned Azure Resource Group name."
  value       = azurerm_resource_group.main.name
}

output "api_fqdn" {
  description = "Public FQDN of the FastAPI Container App."
  value       = azurerm_container_app.api.ingress[0].fqdn
}

output "web_fqdn" {
  description = "Public FQDN of the Next.js Container App."
  value       = azurerm_container_app.web.ingress[0].fqdn
}

output "storage_blob_endpoint" {
  description = "Azure Blob Storage endpoint used by BlobStorageClient."
  value       = azurerm_storage_account.documents.primary_blob_endpoint
}

output "postgres_fqdn" {
  description = "Azure Database for PostgreSQL Flexible Server FQDN."
  value       = azurerm_postgresql_flexible_server.main.fqdn
}
