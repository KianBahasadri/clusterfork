# Retired gateway integrations

Neither integration below is installed or read by the current launchers.
This record retains the removal context; Git history holds the old code.

| Integration | Removed behavior |
| --- | --- |
| Aerolink | `shell/aerolink.sh` exposed `aero`, a Claude Code proxy launcher at `https://capi.aerolink.lat/`, using `AEROLINK_API_KEY` and inline settings |
| Pioneer | `shell/pioneer.sh` exposed `pi`, a Qwen launcher at `https://api.pioneer.ai/v1`, using `PIONEER_API_KEY` and `zai-org/GLM-5.2` |
| OpenCode / OpenCode Go | `shell/opencode.sh` (`oc`), `shell/opencode-claude.sh` (`occ`), `agents/opencode.json`, `notify/opencode/`, `disabled-skills/ask-opencode/`, `scripts/auth_convert.py`, and the OpenCode Go probes/rotation/statusline integration were retired; only Hex Linear dictation retains the private local `opencode` CLI |

Aerolink isolated its environment and cleared cached Anthropic OAuth variables
so the proxy key took precedence. Pioneer also shipped provider rosters in
Qwen and OpenCode and `scripts/enumerate_pioneer.py` for model/pricing/effort
inspection. Those rosters covered Pioneer Auto, Qwen, DeepSeek, Kimi, GLM,
and MiniMax; the provider config and enumeration script were removed together.

Qwen now leaves provider/model selection to its native flows;
see [Agent Configs](../agent-configs.md).
