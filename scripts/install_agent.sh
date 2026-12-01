#!/usr/bin/env bash
set -euo pipefail
case "${AGENT:-claude}" in
  claude) npm install -g --silent @anthropic-ai/claude-code ;;
  openai|local) ;;  # The OpenAI-compatible runner uses the Python standard library.
  *) echo "agent must be claude, openai or local" >&2; exit 1 ;;
esac
