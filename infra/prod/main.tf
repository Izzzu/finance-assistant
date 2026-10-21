# Guard: stop before changing anything if the Azure CLI is signed in somewhere else (e.g. a work account).
data "azurerm_client_config" "current" {
  lifecycle {
    postcondition {
      condition     = self.tenant_id == var.tenant_id && self.subscription_id == var.subscription_id
      error_message = "Signed in to a different tenant or subscription than tenant_id/subscription_id. Sign in to your personal account (infra/README.md) and try again."
    }
  }
}

data "azuread_client_config" "current" {}

locals {
  tags     = { app = "local-accountant", part = "prod", managed_by = "terraform" }
  app_fqdn = "app.${azapi_resource.env.output.properties.defaultDomain}" # the app's address (known before it exists)
}

resource "random_string" "suffix" { # for names that must be unique across Azure
  length  = 6
  upper   = false
  special = false
}

resource "azurerm_resource_group" "app" {
  name     = "rg-local-accountant"
  location = var.location
  tags     = local.tags
}
