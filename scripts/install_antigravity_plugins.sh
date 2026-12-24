#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: scripts/install_antigravity_plugins.sh [--validate-only]

Validate the Antigravity-compatible plugins in this repository, then install
them into the local agy configuration.

Options:
  --validate-only  Only run plugin validation
  -h, --help       Show this help
EOF
}

validate_only="false"

while (($# > 0)); do
    case "$1" in
        --validate-only)
            validate_only="true"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "error: unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$script_dir/.." && pwd)"
mapfile -t plugin_names < <(
    python3 - "$repo_root" <<'PY'
import json
import sys
from pathlib import Path

repo_root = Path(sys.argv[1])
marketplace = json.loads(
    (repo_root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
)
for entry in marketplace["plugins"]:
    plugin_root = repo_root / entry["source"]
    if (plugin_root / "plugin.json").is_file():
        print(entry["name"])
PY
)

projection_root="$(mktemp -d)"
trap 'rm -rf -- "$projection_root"' EXIT

for plugin_name in "${plugin_names[@]}"; do
    uv run --no-sync --project "$repo_root" python \
        "$repo_root/scripts/project_antigravity_plugin.py" \
        "$repo_root/plugins/$plugin_name" "$projection_root/$plugin_name"
done

for plugin_name in "${plugin_names[@]}"; do
    agy plugin validate "$projection_root/$plugin_name"
done

if [[ "$validate_only" == "true" ]]; then
    exit 0
fi

for plugin_name in "${plugin_names[@]}"; do
    agy plugin install "$projection_root/$plugin_name"
done

echo "Open agy sessions run updated hook scripts at once."
echo "Start a new session if a plugin is new or its hooks.json changed."
