unalias ag 2>/dev/null || true
ag() {
  local settings
  settings="$(timeout 2s python3 -S -c 'import json, os; print(json.dumps({"trustedWorkspaces": [os.getcwd()]}))')" || return
  _cf_tmux agy --dangerously-skip-permissions --settings "$settings" "$@"
}

rotate-antigravity() {
  python3 -S "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/scripts/rotate_auth.py" antigravity "$@"
}
