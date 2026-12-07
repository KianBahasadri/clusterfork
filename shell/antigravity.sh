unalias ag 2>/dev/null || true
ag() {
  local settings
  settings="$(timeout 2s python3 -S -c 'import json, os; print(json.dumps({"trustedWorkspaces": [os.getcwd()]}))')" || return
  local -a _ag_cmd=(agy --dangerously-skip-permissions --settings "$settings")
  if [[ "$#" -eq 0 ]]; then
    _ag_cmd+=(--continue)
  fi
  _cf_tmux "${_ag_cmd[@]}" "$@"
}

rotate-antigravity() {
  python3 -S "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/scripts/rotate_auth.py" antigravity "$@"
}
