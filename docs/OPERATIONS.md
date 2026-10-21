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
