# Operations (hosted app)

How to run Local Accountant once it's deployed to Azure Container Apps. Setting up the
infrastructure is in [infra/README.md](../infra/README.md). Shortcuts to keep in mind, such as not
using the app while deploying, are in [future-improvements.md](future-improvements.md).

## How to update the model in the application

The AI model isn't part of any container image. It's a set of files on the `models` file share,
which the `ollama` container mounts read-only and loads into the GPU when it wakes up. Azure never
downloads a model itself: you test it on your Mac and upload exactly that copy.

1. **Get and try it on your Mac.**

   ```bash
   ollama pull qwen3:14b
   ```

   In the local app, choose it under Settings → AI & currency → Advanced and scan the made-up
   statements in `sample/`. For categorization accuracy, run
   `.venv/bin/python tests/eval_llm.py qwen3:14b`. It must fit in the T4's 16 GB of GPU memory:
   at 4-bit, models up to about 14B parameters do.

2. **Upload it** (only that model's files; anything already there is skipped):

   ```bash
   infra/scripts/upload-model.sh qwen3:14b
   ```

   The share holds 10 GB. For a bigger model, raise `quota` in `infra/prod/storage.tf` and
   `terraform apply` first.

3. **Switch the app to it.** Set `llm_model` (categories, notes, questions) and `parser_model`
   (reading statements) in `infra/prod/prod.auto.tfvars`, then:

   ```bash
   cd infra/prod && terraform plan && terraform apply
   ```

   That only changes two environment variables on the `app` container, which creates a new
   revision. Ollama loads the new model the next time it's asked for it.

4. **Check it.** Scan one statement in the app. Expect the first scan to be slower, since it
   loads the new model.

Old models stay on the share: Ollama can't clean up a read-only share. To free the space, delete
the old model's manifest (`manifests/registry.ollama.ai/library/<name>/<tag>`) and any blob that
no other manifest still lists, using `az storage file delete`.

## What happens to deleted data

**In the app, a delete is final.** Deleted rows are overwritten in the database file (SQLite
`secure_delete`), and the hosted app also rewrites each database when it starts (`VACUUM`), so
older leftovers go too. There's no undo in the app.

**In Blob Storage, old copies are soft-deleted on a schedule.** Every save of a user's database
keeps the previous copy as a version:

1. **Restorable for 14 days** (`old_versions_days`): after that, the lifecycle rule
   `expire-old-versions` deletes the version. Azure runs it about once a day.
2. **Soft delete keeps it 14 more days**, then Azure purges it. "Delete my data" in the app works
   the same way: the current copy becomes an old one.

So anything deleted or overwritten is gone from Azure within about four weeks. **Nobody can delete
versions sooner by hand:** that needs Storage Blob Data Owner, which neither you nor the app gets,
so a compromised app can't wipe the history either. To keep a shorter or longer history, change
`old_versions_days` in `prod.auto.tfvars` and apply.

To restore an old copy within those 14 days: in the portal, open the storage account → container
`userdata` → `users/<object id>/finance.db` → **Versions**, and make the one you want current.
