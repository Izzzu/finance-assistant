resource "azurerm_monitor_action_group" "owner" {
  name                = "ag-local-accountant"
  resource_group_name = azurerm_resource_group.app.name
  short_name          = "localacct"
  tags                = local.tags
  email_receiver {
    name          = "owner"
    email_address = var.alert_email
  }
}

# The GPU should scale to zero after use. If it ran for a whole hour, something keeps waking it.
resource "azurerm_monitor_metric_alert" "gpu_running" {
  count               = var.deploy_apps ? 1 : 0
  name                = "gpu-still-running"
  resource_group_name = azurerm_resource_group.app.name
  scopes              = [azurerm_container_app.ollama[0].id]
  description         = "The AI (ollama) hasn't scaled to zero for an hour: something keeps waking it."
  severity            = 2
  frequency           = "PT15M"
  window_size         = "PT1H"
  tags                = local.tags

  criteria {
    metric_namespace = "Microsoft.App/containerApps"
    metric_name      = "Replicas"
    aggregation      = "Minimum"
    operator         = "GreaterThan"
    threshold        = 0
  }

  action {
    action_group_id = azurerm_monitor_action_group.owner.id
  }
}
