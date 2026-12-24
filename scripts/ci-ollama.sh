#!/usr/bin/env bash
# Puts a pinned Ollama release into a folder, for the workflow that tests the offline model.
#
#   scripts/ci-ollama.sh <folder>
set -euo pipefail

version="0.40.25"
# From the release page: https://github.com/ollama/ollama/releases/tag/v0.40.25
sha256="48dae470e2cf4a5d42d36dcf8a9364facef4bd277bf2a7a5e7518a9991d4ef99"

folder="${1:?name the folder to install into}"
archive="$(mktemp)"
trap 'rm -f "$archive"' EXIT

curl --fail --silent --show-error --location --retry 3 --output "$archive" \
  "https://github.com/ollama/ollama/releases/download/v${version}/ollama-linux-amd64.tar.zst"
echo "${sha256}  ${archive}" | sha256sum --check
mkdir -p "$folder"
# The libraries for graphics cards are most of the archive, and a runner has no such card.
tar --extract --zstd --file "$archive" --directory "$folder" \
  --exclude='*cuda*' --exclude='*vulkan*' --exclude='*rocm*'
"$folder/bin/ollama" --version
