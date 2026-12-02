unalias gk grok 2>/dev/null || true

_cf_is_grok_headless() {
  if ! [[ -t 0 && -t 1 ]]; then
    return 0
  fi
  if [[ -n "${GROK_HEADLESS:-}" || -n "${CI:-}" || -n "${NONINTERACTIVE:-}" || -n "${_CF_GROK_CONFIRMED:-}" ]]; then
    return 0
  fi
  local arg
  for arg in "$@"; do
    case "$arg" in
      -p|--single|-p=*|--single=*|--prompt-file|--prompt-file=*|--prompt-json|--prompt-json=*|--output-format|--output-format=*)
        return 0 ;;
      -h|--help|-v|--version|agent)
        return 0 ;;
      clone|completions|dashboard|doctor|du|disk-usage|export|help|inspect|leader|login|logout|mcp|memory|models|plugin|sessions|setup|trace|update|version|worktree|wrap)
        return 0 ;;
    esac
  done
  return 1
}

_cf_confirm_grok() {
  _cf_is_grok_headless "$@" && return 0
  local ans _drain
  read -r -n 1 -p "did you mean to launch grok? y/n " ans
  echo ""
  read -r -t 0.05 -n 10000 _drain 2>/dev/null || true
  [[ "$ans" == [yY] ]]
}

_cf_grok_bin() {
  type -P grok 2>/dev/null || {
    printf 'grok: command not found on PATH\n' >&2
    return 127
  }
}

grok() {
  _cf_confirm_grok "$@" || return 1
  local bin
  bin="$(_cf_grok_bin)" || return $?
  _CF_GROK_CONFIRMED=1 "$bin" "$@"
}

gk() {
  local bin
  bin="$(_cf_grok_bin)" || return $?
  _CF_GROK_CONFIRMED=1 _cf_tmux "$bin" "$@"
}

rotate-grok() {
  python3 -S "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/scripts/rotate_auth.py" grok "$@"
}

