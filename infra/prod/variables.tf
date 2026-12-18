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

variable "alert_email" {
  description = "Where alerts go (e.g. the GPU didn't scale back to zero)."
  type        = string
  sensitive   = true
}

variable "deploy_apps" {
  description = "Stage 2: create the container apps and sign-in. Leave false until the images are in the registry (infra/README.md)."
  type        = bool
  default     = false
}

variable "app_image" {
  description = "The app image to start with, e.g. <registry>.azurecr.io/local-accountant:<tag>. Later deploys change it with az containerapp update."
  type        = string
  default     = ""
}

variable "ollama_version" {
  description = "The ollama/ollama image version, copied into the registry with az acr import."
  type        = string
  default     = "0.40.7"
}

variable "gpu_cpu" {
  description = "vCPUs for the GPU replica (plan decision D8: the smallest Azure accepts; the full T4 profile is 8)."
  type        = number
  default     = 4
}

variable "gpu_memory" {
  description = "Memory for the GPU replica (the full T4 profile is 56Gi)."
  type        = string
  default     = "16Gi"
}

variable "invitees" {
  description = "People to invite, as name => email. Adding someone triggers sending them an invitation."
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "llm_model" {
  description = "Ollama model for categories, notes and questions. It must be on the models share (infra/scripts/upload-model.sh)."
  type        = string
  default     = "qwen3:14b"
}

variable "parser_model" {
  description = "Ollama model for reading statements. Usually the same as llm_model."
  type        = string
  default     = "qwen3:14b"
}

variable "old_versions_days" {
  description = "Days an overwritten or deleted copy of a user database stays restorable, before Azure deletes it (then soft delete keeps it 14 more days). Nobody can delete versions by hand: that needs Storage Blob Data Owner, which nobody gets."
  type        = number
  default     = 14
  validation {
    condition     = var.old_versions_days >= 1
    error_message = "Keep at least one day of history."
  }
}
