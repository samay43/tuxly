#!/bin/bash
# Makes app/src-tauri/brain for the packaged app: a Python that runs from any folder, with the brain
# and its dependencies. Needs pip for nothing else, so the computer's own Python isn't used.
set -euo pipefail

cd "$(dirname "$0")/.."
release=20261215
archive=cpython-3.12.16+$release-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz
checksum=482ab7e324d42b0701f9ae88a8a86e9591b84a9a89d69e91d760796474609aad

target=app/src-tauri/brain
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

curl --fail --silent --show-error --location --retry 3 --output "$work/$archive" \
  "https://github.com/astral-sh/python-build-standalone/releases/download/$release/$archive"
echo "$checksum  $work/$archive" | sha256sum --check --strict
tar --extract --gzip --file "$work/$archive" --directory "$work"

python=$work/python/bin/python3.12
library=$work/python/lib/python3.12
"$python" -m pip install --quiet --disable-pip-version-check --no-compile --require-hashes \
  --only-binary=:all: --requirement brain/requirements-bundle.txt
# Anthropic's own program, which Tuxly may not pass on. The SDK then looks for an installed one.
rm "$library/site-packages/claude_agent_sdk/_bundled/claude"
cp --recursive brain/src/tuxly_brain "$library/site-packages/"

rm -rf "$target"
mkdir -p "$target/bin" "$target/lib"
# Without the parts that only build and install Python packages, or draw windows.
rm -rf "$library"/{ensurepip,idlelib,tkinter,turtledemo,test,site-packages/pip,site-packages/pip-*}
cp "$python" "$target/bin/"
cp --recursive "$library" "$target/lib/"
# The installed folder belongs to root, so Python can't save these later. They are never compared
# with the source, because packaging can change its date.
find "$target" -name __pycache__ -prune -exec rm -r {} +
"$target/bin/python3.12" -m compileall -q --invalidation-mode unchecked-hash "$target/lib"
"$target/bin/python3.12" -I -m tuxly_brain --version
du -sh "$target"
