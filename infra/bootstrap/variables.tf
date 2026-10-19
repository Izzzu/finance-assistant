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

variable "budget_amount" {
  description = "Monthly budget for the whole subscription, in the billing currency."
  type        = number
  default     = 50
}

variable "budget_email" {
  description = "Where budget alerts are sent."
  type        = string
  sensitive   = true
}

variable "budget_start_date" {
  description = "First day of the first budget month (RFC 3339, must be the 1st of a month)."
  type        = string
  default     = "2026-10-01T00:00:00Z"
}
