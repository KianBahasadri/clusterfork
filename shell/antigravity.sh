unalias ag 2>/dev/null || true
ag() {
  local settings resume_id=""
  settings="$(timeout 2s python3 -S -c 'import json, os; print(json.dumps({"trustedWorkspaces": [os.getcwd()]}))')" || return
  local -a _ag_cmd=(agy --dangerously-skip-permissions --settings "$settings")
  if [[ "$#" -eq 0 ]]; then
    resume_id="$(timeout 2s python3 -S -c '
import json, os, pathlib
cwd = os.getcwd()
real = os.path.realpath(cwd)
root = pathlib.Path(os.path.expanduser("~/.gemini/antigravity-cli"))
try:
    mapping = json.loads((root / "cache/last_conversations.json").read_text())
except Exception:
    mapping = {}
cid = mapping.get(cwd) or mapping.get(real) or ""
if isinstance(cid, str) and cid and (root / "brain" / cid).is_dir():
    print(cid)
' 2>/dev/null)" || true
    if [[ -n "$resume_id" ]]; then
      _ag_cmd+=(--resume "$resume_id")
    fi
  fi
  _cf_tmux "${_ag_cmd[@]}" "$@"
}

rotate-antigravity() {
  python3 -S "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/scripts/rotate_auth.py" antigravity "$@"
}
