# Infrastructure (Terraform, Azure)

Local Accountant runs in one Azure Container Apps environment. The full design and its trade-offs
are in the production plan; this folder holds the Terraform.

| Folder | What | State |
|---|---|---|
| `bootstrap/` | Run once: the storage account for Terraform state (sign-in only, versioned, delete lock) and a monthly budget with alerts | Local `terraform.tfstate`, ignored by Git |
| `prod/` | Everything else (from Phase 2) | Remote, in the bootstrap storage account |
| `scripts/` | `upload-model.sh`: copies an Ollama model from your Mac to the models share | |

Running the deployed app (for example changing the AI model) is in
[docs/OPERATIONS.md](../docs/OPERATIONS.md).

The repository is public: real values go only in `*.auto.tfvars` and `backend.hcl`, which Git
ignores. The `example.tfvars` files show what to fill in.

## Before you start

1. **Terraform 1.9 or newer:**

   ```bash
   brew install hashicorp/tap/terraform
   ```

2. **Sign in to your personal Azure account** with the Azure CLI. Terraform uses the CLI's sign-in:

   ```bash
   az login
   az account set --subscription <personal-subscription-id>
   az account show --query "{subscription:name, tenant:tenantId, user:user.name}"
   ```

   If the same machine is also signed in to a work account, that's fine. Both Terraform folders
   name the tenant and subscription explicitly, and refuse to run if they don't match `tenant_id`
   and `subscription_id` in your tfvars. You can also keep a separate CLI profile with
   `AZURE_CONFIG_DIR`.

## Phase 0: bootstrap

```bash
cd infra/bootstrap
cp example.tfvars local.auto.tfvars        # fill in subscription, tenant, budget email
terraform init
terraform plan
terraform apply
terraform output -raw backend_hcl > ../prod/backend.hcl
```

What gets created:

- **Resource group** `rg-local-accountant-tfstate`.
- **Storage account** `stlatfstate<random>`: shared keys off, TLS 1.2, versioning, 30-day soft
  delete, a `CanNotDelete` lock.
- **Container** `tfstate`.
- **Your own access:** *Storage Blob Data Contributor* on the account for your sign-in.
- **A subscription budget** (default 50/month) with alerts at actual 80% and 100%, and at forecast
  100%.

Keep `bootstrap/terraform.tfstate` safe. It's the record of these resources, and Git ignores it.

## Prod (checked in Phase 0, resources from Phase 2)

```bash
cd infra/prod
cp example.tfvars prod.auto.tfvars          # subscription, tenant, home IP (/32)
terraform init -backend-config=backend.hcl
terraform validate
terraform plan                               # no changes yet: only checks the sign-in and state
```
