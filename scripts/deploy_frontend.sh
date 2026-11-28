#!/usr/bin/env bash
# Builds the React app and publishes it to the website bucket behind CloudFront.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/frontend"

WEB_BUCKET="$("$ROOT/scripts/stack_output.sh" WebBucketName)"
DIST_ID="$("$ROOT/scripts/stack_output.sh" DistributionId)"
SITE="$("$ROOT/scripts/stack_output.sh" WebsiteUrl)"

npm ci --no-fund --no-audit
npm run build
"$ROOT/scripts/write_config.sh" dist/config.json

# Hashed assets can be cached forever; index.html and config.json must always be fresh.
aws s3 sync dist "s3://$WEB_BUCKET" --delete \
  --exclude index.html --exclude config.json \
  --cache-control "public,max-age=31536000,immutable"
aws s3 cp dist/index.html "s3://$WEB_BUCKET/index.html" --cache-control "no-cache"
aws s3 cp dist/config.json "s3://$WEB_BUCKET/config.json" --cache-control "no-cache"
aws cloudfront create-invalidation --distribution-id "$DIST_ID" \
  --paths "/index.html" "/config.json" --query "Invalidation.Status" --output text

echo
echo "Website: $SITE"
