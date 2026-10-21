resource "azurerm_log_analytics_workspace" "logs" {
  name                = "log-local-accountant"
  location            = azurerm_resource_group.app.location
  resource_group_name = azurerm_resource_group.app.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  daily_quota_gb      = 0.5 # the app never logs financial data; this just caps cost
  tags                = local.tags
}

# No VNet of our own (plan decision D1): apps reach each other inside the environment.
# Created with azapi: azurerm 4.x sends a MinimumCount for the serverless GPU profile, which Azure rejects.
resource "azapi_resource" "env" {
  type      = "Microsoft.App/managedEnvironments@2025-01-01"
  name      = "cae-local-accountant"
  parent_id = azurerm_resource_group.app.id
  location  = azurerm_resource_group.app.location
  tags      = local.tags

  body = {
    properties = {
      appLogsConfiguration = {
        destination               = "log-analytics"
        logAnalyticsConfiguration = { customerId = azurerm_log_analytics_workspace.logs.workspace_id }
      }
      workloadProfiles = [
        { name = "Consumption", workloadProfileType = "Consumption" },
        # serverless T4: billed per second while running, scales to zero
        { name = "gpu-t4", workloadProfileType = "Consumption-GPU-NC8as-T4" },
      ]
    }
  }

  # never stored in Terraform state
  sensitive_body = {
    properties = {
      appLogsConfiguration = {
        logAnalyticsConfiguration = { sharedKey = azurerm_log_analytics_workspace.logs.primary_shared_key }
      }
    }
  }

  response_export_values = ["properties.defaultDomain"]
}
