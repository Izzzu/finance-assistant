output "resource_group" {
  value = azurerm_resource_group.app.name
}

output "acr_name" {
  value = azurerm_container_registry.acr.name
}

output "acr_login_server" {
  value = azurerm_container_registry.acr.login_server
}

output "models_account" {
  value = azurerm_storage_account.models.name
}

output "userdata_account" {
  value = azurerm_storage_account.userdata.name
}

output "app_url" {
  value     = "https://${local.app_fqdn}"
  sensitive = true # keep the address out of public CI logs
}
