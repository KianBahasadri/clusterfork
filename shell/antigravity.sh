unalias ag 2>/dev/null || true
ag() {
  local settings resume_id=""
  settings="$(timeout 2s python3 -S -c 'import json, os; print(json.dumps({"trustedWorkspaces": [os.getcwd()]}))')" || return
  local -a _ag_cmd=(agy --dangerously-skip-permissions --settings "$settings")
  if [[ "$#" -eq 0 ]]; then
    resume_id="$(timeout 2s python3 -S -c '
import json, os, pathlib, sqlite3, urllib.parse
cwd = os.getcwd()
targets = {os.path.normpath(cwd), os.path.realpath(cwd)}
root = pathlib.Path(os.path.expanduser("~/.gemini/antigravity-cli"))

def matches(uris_raw):
    try:
        uris = json.loads(uris_raw or "[]")
    except Exception:
        return False
    for uri in uris:
        if not isinstance(uri, str):
            continue
        parsed = urllib.parse.urlparse(uri)
        if parsed.scheme != "file":
            continue
        path = urllib.parse.unquote(parsed.path)
        if path and (os.path.normpath(path) in targets or os.path.realpath(path) in targets):
            return True
    return False

try:
    mapping = json.loads((root / "cache/last_conversations.json").read_text())
except Exception:
    mapping = {}
cid = mapping.get(cwd) or mapping.get(os.path.realpath(cwd)) or ""
if not isinstance(cid, str):
    cid = ""

db = root / "conversation_summaries.db"
if not db.is_file():
    if cid and (root / "brain" / cid).is_dir():
        print(cid)
    raise SystemExit

try:
    db_uri = "file:" + urllib.parse.quote(str(db), safe="/:") + "?mode=ro"
    con = sqlite3.connect(db_uri, uri=True, timeout=1.0)
except Exception:
    if cid and (root / "brain" / cid).is_dir():
        print(cid)
    raise SystemExit

try:
    if cid and (root / "brain" / cid).is_dir():
        row = con.execute(
            "SELECT workspace_uris, parent_conversation_id, nesting_depth "
            "FROM conversation_summaries WHERE conversation_id = ?",
            (cid,),
        ).fetchone()
        if row and matches(row[0]) and not row[1] and row[2] == 0:
            print(cid)
            raise SystemExit

    for cand, uris_raw, title, steps in con.execute(
        "SELECT conversation_id, workspace_uris, title, step_count "
        "FROM conversation_summaries "
        "WHERE parent_conversation_id = \"\" AND nesting_depth = 0 AND step_count > 0 "
        "ORDER BY last_modified_time DESC"
    ):
        if not title and steps <= 2:
            continue
        if matches(uris_raw) and (root / "brain" / cand).is_dir():
            print(cand)
            break
except Exception:
    pass
finally:
    con.close()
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
