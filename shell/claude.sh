export CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY=1

# After Opus 5, /model no longer lists 4.8. The custom-option env vars add one
# extra picker row for this launch; they stay scoped to this launch.
unalias cl 2>/dev/null || true
cl() {
  local -a _cl_cmd=(claude --dangerously-skip-permissions --effort max)
  if [[ "$#" -eq 0 || "$1" != -* ]]; then
    _cl_cmd+=(--continue)
  fi
  _cf_tmux \
    -e "ANTHROPIC_CUSTOM_MODEL_OPTION=claude-opus-4-8" \
    -e "ANTHROPIC_CUSTOM_MODEL_OPTION_NAME=Opus 4.8" \
    -e "ANTHROPIC_CUSTOM_MODEL_OPTION_DESCRIPTION=Previous-generation Opus" \
    -- "${_cl_cmd[@]}" "$@"
}

rotate-claude() {
  python3 -S "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/scripts/rotate_auth.py" claude "$@"
}
