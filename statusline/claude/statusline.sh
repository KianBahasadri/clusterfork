#!/usr/bin/env bash
# Claude Code statusLine: model · reasoning effort · account · context · usage
# Fields come from the JSON Claude Code pipes in on stdin (v2.1.x schema).

input=$(cat)

USAGE_CACHE="$HOME/.claude/.usage-cache.json"

# Keep ~/.claude/.usage-cache.json fresh so 5h/weekly still show under fast
# mode (which strips rate_limits from this payload). Harvests rate_limits for
# free when present; otherwise polls the API itself. Non-blocking.
printf '%s' "$input" | python3 -S "$HOME/.claude/claude-usage-fetch.py" >/dev/null 2>&1 &

# One jq pass, one value per line so empty fields are preserved by mapfile.
mapfile -t F < <(
  echo "$input" | jq -r '
    .model.display_name // "?",
    .effort.level // "",
    .context_window.used_percentage // "",
    .rate_limits.five_hour.used_percentage // "",
    .rate_limits.seven_day.used_percentage // ""'
)
model=${F[0]}
effort=${F[1]}
ctx_pct=${F[2]}
h5_pct=${F[3]}
wk_pct=${F[4]}

if [[ -z $h5_pct || -z $wk_pct ]] && [[ -r $USAGE_CACHE ]]; then
  # Fast mode omits rate_limits from the payload above, so fall back to the
  # self-maintained cache for whichever usage field is missing.
  mapfile -t C < <(
    jq -r '.five_hour.used_percentage // "", .seven_day.used_percentage // ""' \
      "$USAGE_CACHE" 2>/dev/null
  )
  [[ -z $h5_pct ]] && h5_pct=${C[0]}
  [[ -z $wk_pct ]] && wk_pct=${C[1]}
fi

# --- Active account -------------------------------------------------------
acct=""
# Claude Code rewrites ~/.claude/.credentials.json as a plain file on login
# and OAuth refresh, destroying symlinks. Recover the active account label by
# matching the live OAuth access token against .credentials.json.<label>.
live_token=$(jq -r '.claudeAiOauth.accessToken // empty' \
  "$HOME/.claude/.credentials.json" 2>/dev/null)
if [[ -n $live_token ]]; then
  for cred in "$HOME/.claude"/.credentials.json.*; do
    [[ -e $cred ]] || continue
    tok=$(jq -r '.claudeAiOauth.accessToken // empty' "$cred" 2>/dev/null)
    if [[ -n $tok && $tok == "$live_token" ]]; then
      acct=${cred##*/}
      acct=${acct#.credentials.json.}
      break
    fi
  done
fi

# 256-color helpers
c() { printf '\e[38;5;%sm' "$1"; }
r=$'\e[0m'

# Pick a color for a usage percentage: green < 50, yellow < 80, else red.
usage_color() {
  local p=${1%%.*}
  [[ -z $p ]] && { printf '245'; return; }
  if   (( p < 50 )); then printf '114'
  elif (( p < 80 )); then printf '221'
  else                    printf '203'
  fi
}

# Render "<label> <int%>" with a severity color, or a dim dash when absent.
usage_seg() {
  local label=$1 pct=$2
  if [[ -z $pct ]]; then
    printf '%s%s %s—%s' "$(c 245)" "$label" "$(c 240)" "$r"
  else
    local col; col=$(usage_color "$pct")
    printf '%s%s %s%.0f%%%s' "$(c 245)" "$label" "$(c "$col")" "$pct" "$r"
  fi
}

sep="$(c 240) · ${r}"

out="$(c 117)${model}${r}"
[[ -n $effort ]] && out+="${sep}$(c 218)${effort}${r}"
[[ -n $acct ]] && out+="${sep}$(c 208)${acct}${r}"
out+="${sep}$(usage_seg ctx "$ctx_pct")"
out+="${sep}$(usage_seg 5h "$h5_pct")"
out+="${sep}$(usage_seg wk "$wk_pct")"

printf '%s' "$out"
