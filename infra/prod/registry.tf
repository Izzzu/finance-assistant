resource "azurerm_container_registry" "acr" {
  name                = "crlocalaccountant${random_string.suffix.result}"
  location            = azurerm_resource_group.app.location
  resource_group_name = azurerm_resource_group.app.name
  sku                 = "Basic"
  admin_enabled       = false # images are pulled with managed identities, never passwords
  tags                = local.tags
}

resource "azurerm_user_assigned_identity" "app" {
  name                = "id-local-accountant-app"
  location            = azurerm_resource_group.app.location
  resource_group_name = azurerm_resource_group.app.name
  tags                = local.tags
}

resource "azurerm_user_assigned_identity" "ollama" {
  name                = "id-local-accountant-ollama"
  location            = azurerm_resource_group.app.location
  resource_group_name = azurerm_resource_group.app.name
  tags                = local.tags
}

resource "azurerm_role_assignment" "acr_pull" {
  for_each = {
    app    = azurerm_user_assigned_identity.app.principal_id
    ollama = azurerm_user_assigned_identity.ollama.principal_id
  }
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = each.value
  principal_type       = "ServicePrincipal"
}
