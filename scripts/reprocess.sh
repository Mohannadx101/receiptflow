#!/usr/bin/env bash
# Re-runs the pipeline on a receipt that's already uploaded (e.g. after a parser fix).
# Usage: scripts/reprocess.sh <receiptId>
# Copying the image onto itself fires a new S3 event with the same key, so the receipt keeps its id,
# isn't treated as a duplicate, and doesn't use the daily Textract budget twice on the same day.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUCKET="$("$ROOT/scripts/stack_output.sh" ReceiptsBucketName)"
KEY="$(aws s3api list-objects-v2 --bucket "$BUCKET" --prefix receipts/ \
  --query "Contents[?contains(Key, '/$1.')].Key | [0]" --output text)"
if [ -z "$KEY" ] || [ "$KEY" = "None" ]; then
  echo "No uploaded file found for receipt $1" >&2; exit 1
fi
aws s3 cp "s3://$BUCKET/$KEY" "s3://$BUCKET/$KEY" --metadata-directive REPLACE --metadata reprocessed=true --only-show-errors
echo "Reprocessing $KEY. Check it in about 10 seconds."
