#!/usr/bin/env bash
# Setup script for a Claude Code cloud environment that runs the job search worker
# (make deploy claude explains the rest). It installs what the worker needs and writes your
# settings files from the environment variables you set; it prints no secret.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v bun >/dev/null || curl -fsSL https://bun.sh/install | bash
export PATH="$HOME/.bun/bin:$PATH"
python3 -m pip install --quiet --user typst
python3 tools/install_portal_clis.py
python3 tools/worker.py files-from-env
test -f pipeline_settings.json || python3 tools/pipeline.py init
