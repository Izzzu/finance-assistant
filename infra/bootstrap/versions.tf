terraform {
  required_version = ">= 1.9"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
  # Runs once with local state (terraform.tfstate here, ignored by Git). It creates the storage
  # account that holds the state of everything else (infra/prod).
}

provider "azurerm" {
  features {}
  subscription_id     = var.subscription_id
  tenant_id           = var.tenant_id
  storage_use_azuread = true # the state account has shared keys turned off

  # Register only what this folder uses. The provider's default list includes slow ones
  # (e.g. Microsoft.HealthcareApis) that stall plans on a new subscription.
  resource_provider_registrations = "none"
  resource_providers_to_register  = ["Microsoft.Storage", "Microsoft.Consumption"]
}
