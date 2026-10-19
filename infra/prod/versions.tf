terraform {
  required_version = ">= 1.9"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
  # State lives in the storage account made by infra/bootstrap. The account details are in
  # backend.hcl (ignored by Git): terraform init -backend-config=backend.hcl
  backend "azurerm" {
    key              = "prod.tfstate"
    use_azuread_auth = true
  }
}

provider "azurerm" {
  features {}
  subscription_id     = var.subscription_id
  tenant_id           = var.tenant_id
  storage_use_azuread = true

  # Register only what this folder uses (see infra/bootstrap/versions.tf).
  resource_provider_registrations = "none"
  resource_providers_to_register = [
    "Microsoft.App", "Microsoft.OperationalInsights", "Microsoft.ContainerRegistry",
    "Microsoft.ManagedIdentity", "Microsoft.Storage", "Microsoft.Insights",
  ]
}
