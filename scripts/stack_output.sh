#!/usr/bin/env bash
# Usage: scripts/stack_output.sh ApiUrl
aws cloudformation describe-stacks --stack-name receiptflow \
  --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
