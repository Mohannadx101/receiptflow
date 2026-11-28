#!/usr/bin/env bash
# Writes the web app's config.json from the stack outputs. Usage: scripts/write_config.sh <path>
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cat > "$1" <<JSON
{
  "apiUrl": "$("$DIR/stack_output.sh" ApiUrl)",
  "region": "${AWS_REGION:-${AWS_DEFAULT_REGION:-$(aws configure get region || echo eu-west-3)}}",
  "userPoolClientId": "$("$DIR/stack_output.sh" UserPoolClientId)"
}
JSON
echo "Wrote $1"
