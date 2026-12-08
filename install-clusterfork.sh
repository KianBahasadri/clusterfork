#!/usr/bin/env bash
# Install clusterfork config into ~/.config/clusterfork.
#
# Render desktop agent settings and update the shared shell and notification files.
# Usage: ./install-clusterfork.sh [--skip-hex] [--hex-microphone pcm2902]

set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
CLUSTERFORK_CONFIG_DIR="$HOME/.config/clusterfork"
DOTENV_SRC="$REPO_DIR/.env"
LOCAL_ENV_DEST="$CLUSTERFORK_CONFIG_DIR/bash_profile.sh"
SYSTEMD_DEST_DIR="$CLUSTERFORK_CONFIG_DIR/systemd"
ROTATE_AUTH_DEST="$CLUSTERFORK_CONFIG_DIR/scripts/rotate_auth.py"
MCP_ROSTER="$REPO_DIR/agents/mcp-servers.json"
MCP_CONFIG_RENDERER="$REPO_DIR/scripts/mcp_config.py"
SKILLS_SRC_DIR="$REPO_DIR/skills"
SHARED_AUTH_ROOT="$HOME/.local/share/clusterfork-auth"
CODEX_AUTH_DIR="$HOME/.codex"
CODEX_AUTH_STORE_DIR="$SHARED_AUTH_ROOT/codex"
CURSOR_AUTH_STORE_DIR="${ROTATE_CURSOR_AUTH_STORE_DIR:-$SHARED_AUTH_ROOT/cursor}"
GROK_AUTH_DIR="$HOME/.grok"
GROK_AUTH_STORE_DIR="$SHARED_AUTH_ROOT/grok"
OPENCODE_AUTH_DIR="$HOME/.local/share/opencode"
OPENCODE_AUTH_STORE_DIR="$SHARED_AUTH_ROOT/opencode"
BASHRC="$HOME/.bashrc"

# Replace a leading $HOME with ~ for shorter display paths.
tildify() {
  if [[ "$1" == "$HOME" || "$1" == "$HOME/"* ]]; then
    printf '~%s' "${1#"$HOME"}"
  else
    printf '%s' "$1"
  fi
}

# A completed step: check, padded label, arrow, shortened dest, optional detail
# naming what the step installs inside that dest (hooks, servers, keys, ...).
step() {
  local detail="${3:-}"
  if [[ -n "$detail" ]]; then
    printf '  ✓  %-19s  →  %s  (%s)\n' "$1" "$(tildify "$2")" "$detail"
  else
    printf '  ✓  %-19s  →  %s\n' "$1" "$(tildify "$2")"
  fi
}

# A fatal error with an optional hint line, then exit.
fail() {
  printf '  ✗  %s\n' "$1" >&2
  [[ -n "${2:-}" ]] && printf '       %s\n' "$2" >&2
  exit 1
}

warn() {
  printf '  !  %s\n' "$1" >&2
  [[ -n "${2:-}" ]] && printf '       %s\n' "$2" >&2
}

validate_profile_file() {
  local label="$1" path="$2"
  if [[ ! -f "$path" || -L "$path" ]]; then
    printf '%s auth: profile must be a regular file: %s\n' "$label" "$path" >&2
    return 1
  fi
  if [[ -z "${path##*/auth.json.}" ]]; then
    printf '%s auth: profile suffix is empty: %s\n' "$label" "$path" >&2
    return 1
  fi
}

atomic_symlink() {
  local target="$1" dest="$2" tmp_link="$3"
  rm -f -- "$tmp_link" || return 1
  ln -s "$target" "$tmp_link" || return 1
  mv -Tf -- "$tmp_link" "$dest" || return 1
}

# Ensure agent auth.json points through the shared store/current link when
# multi-account profiles exist. Also migrates any legacy auth.json.* files
# still sitting in the agent directory. No-op for single-account installs
# (plain auth.json, no suffixed profiles). The relative agent link stays
# portable when the shared store is mounted into a home with a different name.
AUTH_STORE_CONFIGURED=0
configure_shared_auth() {
  local label="$1"
  local agent_dir="$2"
  local store_dir="$3"
  local store_root="${store_dir%/*}"
  local auth_path="$agent_dir/auth.json"
  local current_path="$store_dir/current"
  local agent_link_target
  local active_suffix="" stored_suffix="" only_suffix=""
  local path dest target target_base suffix
  local -a legacy_profiles=()
  local -A available=()

  AUTH_STORE_CONFIGURED=0
  agent_link_target="$(realpath -ms --relative-to="$agent_dir" "$current_path")" ||
    return 1

  if [[ -L "$current_path" ]]; then
    target="$(readlink "$current_path")" || return 1
    target_base="${target##*/}"
    if [[ "$target_base" != auth.json.* ]]; then
      printf '%s auth: invalid current target: %s\n' "$label" "$target" >&2
      return 1
    fi
    stored_suffix="${target_base#auth.json.}"
  elif [[ -e "$current_path" ]]; then
    printf '%s auth: %s must be a symlink\n' "$label" "$current_path" >&2
    return 1
  fi

  if [[ -L "$auth_path" ]]; then
    target="$(readlink "$auth_path")" || return 1
    target_base="${target##*/}"
    case "$target_base" in
      auth.json.*)
        active_suffix="${target_base#auth.json.}"
        ;;
      current)
        active_suffix="$stored_suffix"
        ;;
      *)
        printf '%s auth: unsupported auth link target: %s\n' "$label" "$target" >&2
        return 1
        ;;
    esac
  fi

  for path in "$store_dir"/auth.json.*; do
    [[ -e "$path" || -L "$path" ]] || continue
    validate_profile_file "$label" "$path" || return 1
    available["${path##*/auth.json.}"]=1
  done

  for path in "$agent_dir"/auth.json.*; do
    [[ -e "$path" || -L "$path" ]] || continue
    # Grok maintains this runtime sidecar next to auth.json. It is a lock,
    # not a legacy named profile to migrate into the shared auth store.
    [[ "${path##*/}" == "auth.json.lock" ]] && continue
    validate_profile_file "$label" "$path" || return 1
    suffix="${path##*/auth.json.}"
    dest="$store_dir/auth.json.$suffix"
    if [[ -e "$dest" || -L "$dest" ]]; then
      if [[ ! -f "$dest" || -L "$dest" ]] || ! cmp -s -- "$path" "$dest"; then
        printf '%s auth: conflicting profile exists: %s\n' "$label" "$dest" >&2
        return 1
      fi
    fi
    legacy_profiles+=("$path")
    available["$suffix"]=1
  done

  # A normal single-account installation has only auth.json and no suffixed
  # profiles. Leave it alone until the user opts into profile rotation.
  if (( ${#available[@]} == 0 )); then
    return 0
  fi

  if [[ -e "$auth_path" && ! -L "$auth_path" ]]; then
    printf '%s auth: %s must be a symlink before profiles can be migrated\n' \
      "$label" "$auth_path" >&2
    printf '  Save it with rotate-* --save NAME, then re-run the installer.\n' >&2
    return 1
  fi

  active_suffix="${active_suffix:-$stored_suffix}"
  if [[ -z "$active_suffix" ]]; then
    if (( ${#available[@]} != 1 )); then
      printf '%s auth: cannot determine the active profile\n' "$label" >&2
      return 1
    fi
    for only_suffix in "${!available[@]}"; do
      active_suffix="$only_suffix"
    done
  fi
  if [[ -z "${available[$active_suffix]:-}" ]]; then
    printf '%s auth: active profile is missing: auth.json.%s\n' \
      "$label" "$active_suffix" >&2
    return 1
  fi

  mkdir -p "$agent_dir" "$store_dir" || return 1
  chmod 700 "$store_root" "$store_dir" || return 1

  for path in "${legacy_profiles[@]}"; do
    suffix="${path##*/auth.json.}"
    dest="$store_dir/auth.json.$suffix"
    if [[ -e "$dest" ]]; then
      rm -- "$path" || return 1
    else
      mv -- "$path" "$dest" || return 1
    fi
    chmod 600 "$dest" || return 1
  done
  for path in "$store_dir"/auth.json.*; do
    [[ -f "$path" && ! -L "$path" ]] || continue
    chmod 600 "$path" || return 1
  done

  atomic_symlink "auth.json.$active_suffix" "$current_path" "$store_dir/.current.tmp.$$" || return 1
  atomic_symlink "$agent_link_target" "$auth_path" "$agent_dir/.auth.json.clusterfork.tmp.$$" || return 1

  AUTH_STORE_CONFIGURED=1
}

apply_shared_auth() {
  local label="$1" step_label="$2" agent_dir="$3" store_dir="$4"
  if configure_shared_auth "$label" "$agent_dir" "$store_dir"; then
    if (( AUTH_STORE_CONFIGURED )); then
      step "$step_label" "$store_dir"
    fi
  else
    warn \
      "$label shared auth was not configured; the rest of the install is complete." \
      "Fix the reported auth state, then re-run the installer."
  fi
}

usage() {
  cat <<'EOF'
Install clusterfork config.

Usage:
  ./install-clusterfork.sh [--skip-hex] [--hex-microphone pcm2902]

Options:
  -h, --help              Show this help message
  --skip-hex              Leave the optional Hex integration untouched
  --hex-microphone NAME    Also install the pcm2902 microphone profile

Examples:
  ./install-clusterfork.sh
EOF
}

install_hex=true
hex_options=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    --skip-hex)
      install_hex=false
      shift
      ;;
    --hex-microphone)
      [[ "${2:-}" == pcm2902 ]] || fail "--hex-microphone requires pcm2902"
      hex_options=(--microphone "$2")
      shift 2
      ;;
    *)
      echo "ERROR: unknown option: $1"
      usage
      exit 1
      ;;
  esac
done

printf '  clusterfork  ›  installing config\n'
printf '  from  %s\n\n' "$(tildify "$REPO_DIR")"

command -v python3 >/dev/null || fail "python3 is required" "Needed by the rotate-* commands."
[[ -f "$DOTENV_SRC" ]] || fail "missing $(tildify "$DOTENV_SRC")" "Create it in the repo root with your local environment values."
timeout 45s python3 -B "$REPO_DIR/scripts/install_agent_configs.py" "$REPO_DIR"

# Ensure ~/.bashrc sources clusterfork. Keep $HOME literal so it stays portable,
# and skip if the source line is already present so re-running is idempotent.
SOURCE_LINE="source \"\$HOME${LOCAL_ENV_DEST#"$HOME"}\""
if [[ -f "$BASHRC" ]] && grep -qxF "$SOURCE_LINE" "$BASHRC"; then
  step "unchanged" "$BASHRC"
else
  bashrc_status=created
  if [[ -e "$BASHRC" ]]; then
    bashrc_status=updated
  fi
  printf '\n# clusterfork\n%s\n' "$SOURCE_LINE" >> "$BASHRC"
  step "$bashrc_status" "$BASHRC"
fi

# Shared auth link repair depends on pre-existing home-directory state, so it
# is intentionally best-effort and runs after the deterministic install steps.
apply_shared_auth "Codex" "codex auth" "$CODEX_AUTH_DIR" "$CODEX_AUTH_STORE_DIR"

if timeout 20s python3 -BS "$ROTATE_AUTH_DEST" cursor --repair; then
  if [[ -L "$CURSOR_AUTH_STORE_DIR/current" ]]; then
    step "cursor auth" "$CURSOR_AUTH_STORE_DIR"
  fi
else
  warn \
    "Cursor auth repair failed; the rest of the install is complete." \
    "Fix the reported auth state, then re-run the installer."
fi

apply_shared_auth "Grok" "grok auth" "$GROK_AUTH_DIR" "$GROK_AUTH_STORE_DIR"
apply_shared_auth "OpenCode" "opencode auth" "$OPENCODE_AUTH_DIR" "$OPENCODE_AUTH_STORE_DIR"

# Activate only after the helper, dependencies and auth links are installed.
# A disposable HOME must never change the real user's systemd configuration.
kickoff_manager_env=""
if command -v systemctl >/dev/null 2>&1; then
  kickoff_manager_env="$(timeout 5s systemctl --user show-environment 2>/dev/null)" || kickoff_manager_env=""
fi
if [[ $'\n'"$kickoff_manager_env"$'\n' == *$'\n'"HOME=$HOME"$'\n'* ]]; then
  if timeout 5s systemctl --user link "$SYSTEMD_DEST_DIR"/clusterfork-codex-kickoff.{service,timer} \
      && timeout 5s systemctl --user daemon-reload \
      && timeout 10s systemctl --user enable --now clusterfork-codex-kickoff.timer; then
    step "codex kickoff" "clusterfork-codex-kickoff.timer" "enabled; every 30 minutes"
  else
    warn "Codex kickoff units installed, but the timer could not be enabled." \
      "Run: systemctl --user enable --now clusterfork-codex-kickoff.timer"
  fi
fi
unset kickoff_manager_env

if "$install_hex"; then
  timeout 90s python3 "$REPO_DIR/hex/install.py" "${hex_options[@]}"
fi

if command -v agy >/dev/null 2>&1 \
    && [[ -f "$HOME/.gemini/antigravity-cli/cache/marketplaces/antigravity-plugins-official/marketplace.json" ]]; then
  for plugin in gmail gdrive gdocs gsheets gslides gcalendar; do
    if [[ ! -d "$HOME/.gemini/config/plugins/$plugin" ]]; then
      if timeout 30s agy plugin install "${plugin}@antigravity-plugins-official" >/dev/null; then
        step "antigravity plugin" "$HOME/.gemini/config/plugins/$plugin" "installed"
      else
        warn "Antigravity plugin install failed: $plugin" \
          "Run: agy plugin install ${plugin}@antigravity-plugins-official"
      fi
    fi
  done
fi

# Shell commands: one line per launcher, its target, and fixed flags.
printf '\n  Shell commands\n'
printf '    %-5s %-18s %s\n' cl "claude" "--dangerously-skip-permissions --effort max"
printf '    %-5s %-18s %s\n' cmd "cmd" "--trust --resume --yolo (explicit yolo flags skip --resume)"
printf '    %-5s %-18s %s\n' cc "codex resume" "--yolo"
printf '    %-5s %-18s %s\n' ca "cursor-agent" "--yolo"
printf '    %-5s %-18s %s\n' oc "opencode" ""
printf '    %-5s %-18s %s\n' occ "claude (Go)" "--dangerously-skip-permissions --effort \$OCC_EFFORT (max)"
printf '    %-5s %-18s %s\n' ag "agy" "--dangerously-skip-permissions; trusts \$PWD and adds --continue when bare"
printf '    %-5s %-18s %s\n' gk "grok" ""
printf '    %-5s %-18s %s\n' chrome "prime-run google-chrome" "--ozone-platform=x11 --remote-debugging-port=9222 (background)"
printf '    %-5s %-18s %s\n' codeview "bin/codeview" "start|stop|restart|reload|status|open (no args = start)"
printf '    %-5s %-18s %s\n' "rotate-*" "rotate_auth.py" "[name] --save name --delete name --unhook --list --kickoff [names]"

# Skills: enabled and disabled groups, with short descriptions from metadata.
python3 - "$SKILLS_SRC_DIR" "$REPO_DIR/disabled-skills" <<'PY'
from pathlib import Path
import shutil
import sys
import textwrap

skills = []
for status, directory in (("enabled", sys.argv[1]), ("disabled", sys.argv[2])):
    skills.extend((status, skill) for skill in sorted(Path(directory).glob("*/SKILL.md")))
if not skills:
    sys.exit(0)
name_width = min(32, max(len(skill.parent.name) for _, skill in skills))
tag_width = len("[disabled]")
columns = shutil.get_terminal_size(fallback=(120, 24)).columns
description_width = max(24, columns - name_width - tag_width - 7)
print("\n  Skills")
previous_status = None
for status, skill in skills:
    if previous_status is not None and status != previous_status:
        print()
    previous_status = status
    header = skill.read_text(encoding="utf-8", errors="replace").partition("\n---")[0]
    description = []
    collecting = False
    for line in header.splitlines():
        if line.startswith("description:"):
            value = line.partition(":")[2].strip()
            collecting = value in {">", ">-", ">+", "|", "|-", "|+"}
            if not collecting:
                description.append(value)
                break
        elif collecting:
            if line and not line[0].isspace():
                break
            description.append(line.strip())
    summary = " ".join(" ".join(description).split()).strip("\"'")
    summary = summary.partition(". ")[0].rstrip(".")
    summary = textwrap.shorten(summary, width=description_width, placeholder="…")
    name = skill.parent.name
    tag = f"[{status}]"
    if len(name) > name_width:
        print(f"    {tag:<{tag_width}} {name}")
        tag, name = "", ""
    print(f"    {tag:<{tag_width}} {name:<{name_width}}  {summary}")
PY

# MCP: enabled and disabled groups, with each server's URL or command.
python3 "$MCP_CONFIG_RENDERER" summary --roster "$MCP_ROSTER"

printf '\n  ✓  done\n\n'
printf '  Restart your shell or run:\n'
printf '    source ~/.bashrc\n'
printf '\n'
