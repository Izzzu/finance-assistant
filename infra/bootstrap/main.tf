# Guard: stop before changing anything if the Azure CLI is signed in somewhere else (e.g. a work account).
data "azurerm_client_config" "current" {
  lifecycle {
    postcondition {
      condition     = self.tenant_id == var.tenant_id && self.subscription_id == var.subscription_id
      error_message = "Signed in to a different tenant or subscription than tenant_id/subscription_id. Sign in to your personal account (infra/README.md) and try again."
    }
  }
}

data "azurerm_subscription" "current" {}

locals {
  tags = { app = "local-accountant", part = "bootstrap", managed_by = "terraform" }
}

resource "azurerm_resource_group" "tfstate" {
  name     = "rg-local-accountant-tfstate"
  location = var.location
  tags     = local.tags
}

resource "random_string" "suffix" {
  length  = 6
  upper   = false
  special = false
}

# Holds Terraform state. Sign-in (Entra) only: no access keys, no public blobs, every version kept.
resource "azurerm_storage_account" "tfstate" {
  name                            = "stlatfstate${random_string.suffix.result}"
  resource_group_name             = azurerm_resource_group.tfstate.name
  location                        = azurerm_resource_group.tfstate.location
  account_tier                    = "Standard"
  account_replication_type        = "ZRS"
  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  shared_access_key_enabled       = false
  default_to_oauth_authentication = true
  allow_nested_items_to_be_public = false
  tags                            = local.tags

  blob_properties {
    versioning_enabled = true
    delete_retention_policy {
      days = 30
    }
    container_delete_retention_policy {
      days = 30
    }
  }
}

resource "azurerm_storage_container" "tfstate" {
  name                  = "tfstate"
  storage_account_id    = azurerm_storage_account.tfstate.id
  container_access_type = "private"
}

# You read and write state with your own sign-in.
resource "azurerm_role_assignment" "state_owner" {
  scope                = azurerm_storage_account.tfstate.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_management_lock" "tfstate" {
  name       = "keep-terraform-state"
  scope      = azurerm_storage_account.tfstate.id
  lock_level = "CanNotDelete"
  notes      = "Holds the Terraform state of local-accountant. Remove this lock only on purpose."
}

# Created first, before anything that costs money (plan §10): actual 80% and 100%, forecast 100%.
resource "azurerm_consumption_budget_subscription" "monthly" {
  name            = "local-accountant-monthly"
  subscription_id = data.azurerm_subscription.current.id
  amount          = var.budget_amount
  time_grain      = "Monthly"

  time_period {
    start_date = var.budget_start_date
  }

  notification {
    enabled        = true
    threshold      = 80
    threshold_type = "Actual"
    operator       = "GreaterThanOrEqualTo"
    contact_emails = [var.budget_email]
  }

  notification {
    enabled        = true
    threshold      = 100
    threshold_type = "Actual"
    operator       = "GreaterThanOrEqualTo"
    contact_emails = [var.budget_email]
  }

  notification {
    enabled        = true
    threshold      = 100
    threshold_type = "Forecasted"
    operator       = "GreaterThanOrEqualTo"
    contact_emails = [var.budget_email]
  }
}
