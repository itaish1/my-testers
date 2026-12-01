# shellcheck shell=bash
# workflow_dispatch already has 25 inputs. Select the runner through the model
# prefix, or the AGENT environment/repository variable, preserving existing inputs.
AGENT=${AGENT:-claude}
MODEL=${MODEL:-sonnet}
case "$MODEL" in
  openai:*) AGENT=openai; MODEL=${MODEL#openai:} ;;
  local:*) AGENT=local; MODEL=${MODEL#local:} ;;
esac
case "$AGENT" in
  claude) ;;
  openai|local)
    case "$MODEL" in
      ""|sonnet|opus|haiku|default) echo "Set model to an image and tool capable model for the selected agent" >&2; return 1 ;;
    esac
    [ -z "${REPAIR:-}" ] || { echo "repair currently requires agent=claude" >&2; return 1; }
    ;;
  *) echo "agent must be claude, openai or local" >&2; return 1 ;;
esac
case "$MODEL" in
  *[[:cntrl:]]*) echo "model contains unsupported control characters" >&2; return 1 ;;
esac
[ "$AGENT" != local ] || [ -n "${LLM_BASE_URL:-}" ] || { echo "local agent needs llm_base_url, including /v1" >&2; return 1; }
export AGENT MODEL
