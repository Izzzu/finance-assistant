# Stage 2 (deploy_apps = true), once the images are in the registry.

# The AI: Ollama on a serverless T4 GPU. Internal ingress: only apps in this environment reach it.
resource "azurerm_container_app" "ollama" {
  count                        = var.deploy_apps ? 1 : 0
  name                         = "ollama"
  container_app_environment_id = azapi_resource.env.id
  resource_group_name          = azurerm_resource_group.app.name
  revision_mode                = "Single"
  workload_profile_name        = "gpu-t4"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.ollama.id]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.ollama.id
  }

  ingress {
    external_enabled           = false
    target_port                = 11434
    transport                  = "http"
    allow_insecure_connections = true # plain HTTP inside the environment only
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas               = 0 # scales to zero when idle
    max_replicas               = 1
    cooldown_period_in_seconds = 300

    http_scale_rule {
      name                = "http"
      concurrent_requests = "10"
    }

    container {
      name   = "ollama"
      image  = "${azurerm_container_registry.acr.login_server}/ollama/ollama:${var.ollama_version}"
      cpu    = var.gpu_cpu
      memory = var.gpu_memory

      env {
        name  = "OLLAMA_HOST"
        value = "0.0.0.0:11434"
      }
      env {
        name  = "OLLAMA_MODELS"
        value = "/models"
      }
      env {
        name  = "OLLAMA_NOPRUNE" # the model share is read-only
        value = "1"
      }
      env {
        name  = "OLLAMA_KEEP_ALIVE"
        value = "30m"
      }
      env {
        name  = "OLLAMA_NUM_PARALLEL"
        value = "1"
      }

      volume_mounts {
        name = "models"
        path = "/models"
      }
    }

    volume {
      name         = "models"
      storage_type = "AzureFile"
      storage_name = azurerm_container_app_environment_storage.models.name
    }
  }

  depends_on = [azurerm_role_assignment.acr_pull]
}

# The app: one replica (in-memory jobs, one writer), home IP only, Easy Auth in front (auth.tf).
resource "azurerm_container_app" "app" {
  count                        = var.deploy_apps ? 1 : 0
  name                         = "app"
  container_app_environment_id = azapi_resource.env.id
  resource_group_name          = azurerm_resource_group.app.name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app.id]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.app.id
  }

  secret {
    name  = "microsoft-provider-authentication-secret" # read by Easy Auth
    value = azuread_application_password.easyauth.value
  }

  ingress {
    external_enabled           = true
    target_port                = 8765
    transport                  = "auto"
    allow_insecure_connections = false
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
    # Home IP only. Iterating by index keeps the addresses masked in plans (the repo is public).
    dynamic "ip_security_restriction" {
      for_each = range(nonsensitive(length(var.home_ip_cidrs)))
      content {
        name             = "home-${ip_security_restriction.value}"
        action           = "Allow"
        ip_address_range = var.home_ip_cidrs[ip_security_restriction.value]
      }
    }
  }

  template {
    min_replicas = 1
    max_replicas = 1

    container {
      name   = "app"
      image  = var.app_image
      cpu    = 0.5
      memory = "1Gi"

      env {
        name  = "LOCAL_ACCOUNTANT_BLOB_URL"
        value = "${azurerm_storage_account.userdata.primary_blob_endpoint}${azurerm_storage_container.userdata.name}"
      }
      env {
        name  = "AZURE_CLIENT_ID" # which managed identity to use for Blob Storage
        value = azurerm_user_assigned_identity.app.client_id
      }
      env {
        name  = "LOCAL_ACCOUNTANT_LLM_URL"
        value = "http://ollama"
      }
      env {
        name  = "LOCAL_ACCOUNTANT_LLM_HOSTS"
        value = "ollama"
      }
      env {
        name  = "LOCAL_ACCOUNTANT_LLM_MODEL"
        value = var.llm_model
      }
      env {
        name  = "LOCAL_ACCOUNTANT_PARSER_MODEL"
        value = var.parser_model
      }
      env {
        name  = "LOCAL_ACCOUNTANT_ALLOWED_HOSTS"
        value = local.app_fqdn
      }

      liveness_probe {
        transport = "HTTP"
        port      = 8765
        path      = "/healthz"
      }
      readiness_probe {
        transport = "HTTP"
        port      = 8765
        path      = "/healthz"
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].container[0].image] # deploys change the image (az containerapp update)
    precondition {
      condition     = var.app_image != ""
      error_message = "Set app_image to the image built with az acr build (infra/README.md)."
    }
  }

  depends_on = [azurerm_role_assignment.acr_pull, azurerm_role_assignment.app_userdata]
}
