# Guard: stop before changing anything if the Azure CLI is signed in somewhere else (e.g. a work account).
data "azurerm_client_config" "current" {
  lifecycle {
    postcondition {
      condition     = self.tenant_id == var.tenant_id && self.subscription_id == var.subscription_id
      error_message = "Signed in to a different tenant or subscription than tenant_id/subscription_id. Sign in to your personal account (infra/README.md) and try again."
    }
  }
}

# The Container Apps environment, apps, storage and Entra sign-in are added in Phase 2
# (.context/PRODUCTION-PLAN.md §11).
