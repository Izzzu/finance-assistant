output "backend_hcl" {
  description = "Backend settings for infra/prod: terraform output -raw backend_hcl > ../prod/backend.hcl"
  value       = <<-EOT
    resource_group_name  = "${azurerm_resource_group.tfstate.name}"
    storage_account_name = "${azurerm_storage_account.tfstate.name}"
    container_name       = "${azurerm_storage_container.tfstate.name}"
    subscription_id      = "${var.subscription_id}"
    tenant_id            = "${var.tenant_id}"
  EOT
  sensitive   = true # the repository is public, so keep subscription details out of CI logs
}
