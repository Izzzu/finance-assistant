# The user databases: the only copy of the household's data (plan §6). Sign-in only, versioned, locked.
resource "azurerm_storage_account" "userdata" {
  name                            = "stlauserdata${random_string.suffix.result}"
  location                        = azurerm_resource_group.app.location
  resource_group_name             = azurerm_resource_group.app.name
  account_tier                    = "Standard"
  account_replication_type        = "ZRS"
  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  shared_access_key_enabled       = false
  default_to_oauth_authentication = true
  allow_nested_items_to_be_public = false
  tags                            = local.tags

  blob_properties {
    versioning_enabled = true # every save is a version you can go back to
    delete_retention_policy {
      days = 14
    }
    container_delete_retention_policy {
      days = 14
    }
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_storage_container" "userdata" {
  name                  = "userdata"
  storage_account_id    = azurerm_storage_account.userdata.id
  container_access_type = "private"
}

resource "azurerm_storage_management_policy" "userdata" {
  storage_account_id = azurerm_storage_account.userdata.id
  rule {
    name    = "expire-old-versions"
    enabled = true
    filters {
      blob_types   = ["blockBlob"]
      prefix_match = ["userdata/users/"]
    }
    actions {
      version { # an overwritten or deleted copy: restorable this long, then soft delete keeps it 14 more days
        delete_after_days_since_creation = var.old_versions_days
      }
    }
  }
}

resource "azurerm_management_lock" "userdata" {
  name       = "keep-user-data"
  scope      = azurerm_storage_account.userdata.id
  lock_level = "CanNotDelete"
  notes      = "Holds the only copy of the household's data. Remove this lock only on purpose."
}

locals {
  userdata_container_scope = "${azurerm_storage_account.userdata.id}/blobServices/default/containers/${azurerm_storage_container.userdata.name}"
}

resource "azurerm_role_assignment" "app_userdata" { # the app reads and saves the user databases
  scope                = local.userdata_container_scope
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "me_userdata" { # you, the operator: restore versions, move your data in
  scope                = local.userdata_container_scope
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = data.azurerm_client_config.current.object_id
}

# The AI model files (public, no personal data). A file share mount needs the account key.
resource "azurerm_storage_account" "models" {
  name                            = "stlamodels${random_string.suffix.result}"
  location                        = azurerm_resource_group.app.location
  resource_group_name             = azurerm_resource_group.app.name
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  allow_nested_items_to_be_public = false
  tags                            = local.tags
}

resource "azurerm_storage_share" "models" {
  name               = "models"
  storage_account_id = azurerm_storage_account.models.id
  quota              = 15 # GB; qwen3:14b is about 9.3 GB
}

resource "azurerm_container_app_environment_storage" "models" {
  name                         = "models"
  container_app_environment_id = azapi_resource.env.id
  account_name                 = azurerm_storage_account.models.name
  share_name                   = azurerm_storage_share.models.name
  access_key                   = azurerm_storage_account.models.primary_access_key
  access_mode                  = "ReadOnly"
}
