# Copy to prod.auto.tfvars (ignored by Git) and fill in. Never commit the real values.
subscription_id = "00000000-0000-0000-0000-000000000000" # your personal subscription
tenant_id       = "00000000-0000-0000-0000-000000000000" # your personal Entra tenant
home_ip_cidrs   = ["203.0.113.7/32"]                     # your home's public IPv4: curl -4 https://ifconfig.me
alert_email     = "you@example.com"                      # where alerts go
deploy_apps     = false                                  # stage 1 first; see infra/README.md
# app_image     = "<registry>.azurecr.io/local-accountant:<tag>"
# invitees      = { partner = "name@example.com" }      # sends them an invitation email
# llm_model     = "qwen3:14b"                            # must be on the models share (docs/OPERATIONS.md)
# parser_model  = "qwen3:14b"
