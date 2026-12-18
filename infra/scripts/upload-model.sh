#!/usr/bin/env bash
# Upload one Ollama model from this computer to the "models" file share (Phase 2), e.g.:
#   infra/scripts/upload-model.sh qwen3:14b
# Only that model's manifest and the files it lists are sent, so Azure runs exactly the model you
# tested and never downloads anything itself. Files already there with the same size are skipped.
set -euo pipefail

model="${1:-qwen3:14b}"
name="${model%%:*}"
tag="${model#*:}"
src="${OLLAMA_MODELS:-$HOME/.ollama/models}"
manifest="manifests/registry.ollama.ai/library/$name/$tag"
[ -f "$src/$manifest" ] || { echo "No $model in $src (ollama pull $model first)." >&2; exit 1; }

cd "$(dirname "$0")/../prod"
account=$(terraform output -raw models_account)
group=$(terraform output -raw resource_group)
# The share holds only public model files; its key is used for this upload and not stored.
AZURE_STORAGE_KEY=$(az storage account keys list -n "$account" -g "$group" --query '[0].value' -o tsv)
export AZURE_STORAGE_ACCOUNT="$account" AZURE_STORAGE_KEY

mkdirs() {  # create each folder level of a path in the share
  local path="" part
  IFS=/ read -ra parts <<< "$1"
  for part in "${parts[@]}"; do
    path="${path:+$path/}$part"
    az storage directory create --share-name models --name "$path" --only-show-errors >/dev/null
  done
}

upload() {  # local file, path in the share
  local size remote
  size=$(stat -f %z "$1" 2>/dev/null || stat -c %s "$1")
  remote=$(az storage file show --share-name models --path "$2" --query properties.contentLength -o tsv 2>/dev/null || true)
  if [ "$remote" = "$size" ]; then
    echo "  already there: $2"
    return
  fi
  echo "  uploading $2 ($((size / 1048576)) MB)"
  # --path is the folder: the file keeps its own name (this az version rejects "folder/name" here)
  az storage file upload --share-name models --source "$1" --path "$(dirname "$2")" --only-show-errors >/dev/null
}

mkdirs blobs
mkdirs "$(dirname "$manifest")"
# Newer Ollama creates these at start-up and fails every request when it can't (the share is
# read-only). Empty is enough: it still reads the manifest above.
mkdirs manifests-v2
mkdirs metadata
for digest in $(python3 -c 'import json,sys; m=json.load(open(sys.argv[1])); print(" ".join([m["config"]["digest"]] + [l["digest"] for l in m["layers"]]))' "$src/$manifest"); do
  f="${digest/:/-}"
  upload "$src/blobs/$f" "blobs/$f"
done
upload "$src/$manifest" "$manifest"  # last, so Ollama never sees a half-uploaded model
echo "Done: $model is in the models share of $account."
