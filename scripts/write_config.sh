#!/usr/bin/env bash
# Writes the web app's config.json from the stack outputs. Usage: scripts/write_config.sh <path>
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cat > "$1" <<JSON
{
  "apiUrl": "$("$DIR/stack_output.sh" ApiUrl)",
  "region": "$(aws configure get region)",
  "userPoolClientId": "$("$DIR/stack_output.sh" UserPoolClientId)"
}
JSON
echo "Wrote $1"
