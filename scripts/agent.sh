# shellcheck shell=bash
# Shared dispatch; sourced from the checkout root by each platform.
source scripts/agent_config.sh || return 1
case "${AGENT:-claude}" in
  claude) source scripts/llm_env.sh || return 1 ;;
  openai|local) ;;
  *) echo "agent must be claude, openai or local" >&2; return 1 ;;
esac

run_agent() {
  if [ "${AGENT:-claude}" = claude ]; then
    claude -p "$1" --model "${MODEL:-sonnet}" --max-turns "$2" --output-format json --allowedTools "$3"
  else
    python3 scripts/openai_agent.py --prompt "$1" --max-turns "$2" --platform "$PLATFORM" \
      --out "${AGENT_DIR:-results/$PERSONA}"
  fi
}
