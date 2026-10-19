variable "subscription_id" {
  description = "Azure subscription."
  type        = string
  validation {
    condition     = can(regex("^[0-9a-f]{8}-([0-9a-f]{4}-){3}[0-9a-f]{12}$", var.subscription_id))
    error_message = "subscription_id must be a subscription GUID."
  }
}

variable "tenant_id" {
  description = "Your personal Entra tenant (not an employer's)."
  type        = string
  validation {
    condition     = can(regex("^[0-9a-f]{8}-([0-9a-f]{4}-){3}[0-9a-f]{12}$", var.tenant_id))
    error_message = "tenant_id must be a tenant GUID."
  }
}

variable "location" {
  description = "Azure region (plan decision D2)."
  type        = string
  default     = "swedencentral"
}

variable "home_ip_cidrs" {
  description = "Public IPv4 addresses allowed to open the app, as /32 CIDRs. Container Apps has no IPv6."
  type        = list(string)
  sensitive   = true # the repository is public: plans print this masked
  validation {
    condition = length(var.home_ip_cidrs) > 0 && alltrue([
      for c in var.home_ip_cidrs : can(regex("^(\\d{1,3}\\.){3}\\d{1,3}/(3[0-2]|[12]?\\d)$", c)) && can(cidrhost(c, 0))
    ])
    error_message = "home_ip_cidrs must list IPv4 CIDRs such as \"203.0.113.7/32\"."
  }
}
