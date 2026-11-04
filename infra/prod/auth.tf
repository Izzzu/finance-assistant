# Sign-in: Microsoft Entra ID in your personal tenant, only for people assigned to the app (plan §7).

resource "azuread_application" "app" {
  display_name     = "Local Accountant"
  sign_in_audience = "AzureADMyOrg"
  owners           = [data.azuread_client_config.current.object_id]

  web {
    redirect_uris = ["https://${local.app_fqdn}/.auth/login/aad/callback"]
    implicit_grant {
      id_token_issuance_enabled = true
    }
  }
}

resource "azuread_service_principal" "app" {
  client_id                    = azuread_application.app.client_id
  app_role_assignment_required = true # only assigned people can sign in
  owners                       = [data.azuread_client_config.current.object_id]
}

resource "time_rotating" "easyauth" {
  rotation_days = 365
}

resource "azuread_application_password" "easyauth" {
  application_id      = azuread_application.app.id
  display_name        = "easy-auth"
  end_date            = timeadd(time_rotating.easyauth.id, "9504h") # 396 days: a month of overlap
  rotate_when_changed = { rotation = time_rotating.easyauth.id }
}

locals {
  default_access = "00000000-0000-0000-0000-000000000000" # "Default Access": just sign in, no special role
}

resource "azuread_app_role_assignment" "me" {
  app_role_id         = local.default_access
  principal_object_id = data.azuread_client_config.current.object_id
  resource_object_id  = azuread_service_principal.app.object_id
}

data "azuread_service_principal" "msgraph" {
  client_id = "00000003-0000-0000-c000-000000000000" # Microsoft Graph
}

# Consent to the sign-in permissions for everyone in the tenant. Guests can't consent themselves,
# so without this an invitee sees "Need admin approval".
resource "azuread_service_principal_delegated_permission_grant" "sign_in" {
  service_principal_object_id          = azuread_service_principal.app.object_id
  resource_service_principal_object_id = data.azuread_service_principal.msgraph.object_id
  claim_values                         = ["openid", "profile", "email"]
}

# Each invitee gets an email from Microsoft. Keys are names (e.g. "partner"), so emails don't appear in plans.
resource "azuread_invitation" "household" {
  for_each           = nonsensitive(toset(keys(var.invitees)))
  user_email_address = var.invitees[each.key]
  redirect_url       = "https://${local.app_fqdn}"
  message {
    body = "You're invited to Local Accountant, a private finance app for our household. It opens only from home."
  }
}

resource "azuread_app_role_assignment" "household" {
  for_each            = azuread_invitation.household
  app_role_id         = local.default_access
  principal_object_id = each.value.user_id
  resource_object_id  = azuread_service_principal.app.object_id
}

# Easy Auth on the app (azurerm can't set this yet).
resource "azapi_resource" "app_auth" {
  count     = var.deploy_apps ? 1 : 0
  type      = "Microsoft.App/containerApps/authConfigs@2024-03-01"
  name      = "current"
  parent_id = azurerm_container_app.app[0].id
  body = {
    properties = {
      platform = { enabled = true }
      globalValidation = {
        unauthenticatedClientAction = "RedirectToLoginPage"
        redirectToProvider          = "azureactivedirectory"
        excludedPaths               = ["/healthz"]
      }
      identityProviders = {
        azureActiveDirectory = {
          enabled = true
          registration = {
            clientId                = azuread_application.app.client_id
            clientSecretSettingName = "microsoft-provider-authentication-secret"
            openIdIssuer            = "https://login.microsoftonline.com/${var.tenant_id}/v2.0"
          }
        }
      }
      login = {
        cookieExpiration = { convention = "FixedTime", timeToExpiration = "7.00:00:00" }
      }
    }
  }
}
