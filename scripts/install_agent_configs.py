"""Normalize the user-level configuration read by Clusterfork's desktop agents."""

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import sys
from tempfile import NamedTemporaryFile
import tomllib

import codex_hook_trust
from mcp_config import (
    claude_plugin_files, inject_toml, load_dotenv, load_roster, render_claude_user,
    render_codex_source, render_json, render_toml,
)


INSTRUCTIONS = "AGENTS.md AGENTS.override.md AGENT.md Agents.md CLAUDE.md Claude.md CLAUDE.local.md GEMINI.md QWEN.md"
ANTIGRAVITY_OFFICIAL_PLUGINS = ("gmail", "gdrive", "gdocs", "gsheets", "gslides", "gcalendar")


def check_path(home, path, kind, *, writable=True):
    if not path.is_relative_to(home) or path == home:
        raise ValueError(f"managed path must be inside HOME: {path}")
    for parent in (home, *reversed(path.parents[:len(path.relative_to(home).parts) - 1])):
        # Validation visits the home and each ancestor without following symlinks.
        try:
            mode = parent.lstat().st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(mode):
            raise ValueError(f"managed path has a symlink or non-directory parent: {parent}")
        if writable and (not mode & 0o222 or not os.access(parent, os.W_OK | os.X_OK)):
            raise ValueError(f"managed directory is unwritable: {parent}")
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return
    if kind in {"drop", "link"} and (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
        return
    is_valid = stat.S_ISDIR(mode) if kind in {"dir", "drop"} else stat.S_ISREG(mode)
    if not is_valid:
        raise ValueError(f"managed path must be a regular {kind}: {path}")
    if writable and (not mode & 0o222 or not os.access(path, os.W_OK)):
        raise ValueError(f"managed {kind} is unwritable: {path}")


def _change_status(existed, changed):
    if not existed:
        return "created"
    return "updated" if changed else "unchanged"


def write_file(path, content, mode):
    if path.exists() and path.read_bytes() == content and stat.S_IMODE(path.stat().st_mode) == mode:
        return False
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), mode)
            stream.write(content)
            stream.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    return True


def remove(path):
    if not path.is_symlink() and path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def json_state(path):
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError):
        raise ValueError(f"invalid JSON in runtime state: {path}") from None
    if not isinstance(data, dict):
        raise ValueError(f"expected a JSON object in runtime state: {path}")
    return data


def json_bytes(data):
    return (json.dumps(data, indent=2) + "\n").encode()


def render_codex(src, dest, home, roster, dotenv):
    notifier = ".config/clusterfork/bin/clusterfork-notify"
    command_path = json.dumps(shlex.quote(str(home / notifier)), ensure_ascii=False)[1:-1]
    text = render_codex_source(src, roster, dotenv).replace("${HOME}/" + notifier, command_path)
    parsed = tomllib.loads(text)
    state = {}
    for event, groups in parsed.get("hooks", {}).items():
        name = re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()
        for i, group in enumerate(groups):
            for j, handler in enumerate(group["hooks"]):
                if handler["type"] == "command":
                    state[f"{dest}:{name}:{i}:{j}"] = {"trusted_hash": codex_hook_trust.trust_hash_for_handler(
                        name, handler, matcher=group.get("matcher"))}
    result = text.rstrip() + "\n\n" + codex_hook_trust.format_hooks_state_toml(state)
    tomllib.loads(result)
    return result.encode()


def _read_regular_tree(source, label):
    files = {}
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if "__pycache__" in relative.parts:
            continue
        if path.is_symlink():
            raise ValueError(f"{label} must contain regular files: {path}")
        if path.is_file():
            mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
            files[relative] = (path.read_bytes(), mode)
    return files


def read_skills(source, *, normalize=False, aliases_only=False):
    if not source.is_dir():
        raise ValueError(f"missing skill source: {source}")
    files = {}
    for skill in sorted(source.glob("*/SKILL.md")):
        directory = skill.parent
        name = directory.name.replace("_", "-") if normalize else directory.name
        if aliases_only and directory.name == name:
            continue
        for relative, (content, mode) in _read_regular_tree(directory, "skill source").items():
            if relative == Path("SKILL.md") and name != directory.name:
                text = content.decode()
                content = text.replace(f"name: {directory.name}\n", f"name: {name}\n").replace(
                    f"/{directory.name}", f"/{name}").encode()
            files[Path(name) / relative] = (content, mode)
    return files


def read_tree(source):
    if not source.is_dir():
        raise ValueError(f"missing configuration source: {source}")
    return _read_regular_tree(source, "configuration source")


def plan_tree(home, root, tree, files, directories, drops):
    check_path(home, root, "dir")
    expected = {root / relative for relative in tree}
    parents = {root}
    for path in expected:
        parents.update(parent for parent in path.parents if parent.is_relative_to(root))
    for parent in sorted(parents):
        check_path(home, parent, "dir")
        if parent.is_dir():
            drops.update(child for child in parent.iterdir() if child not in expected and child not in parents)
    directories.update(parents)
    files.update({root / path: entry for path, entry in tree.items()})


def install(repo):
    home = Path(os.path.abspath(Path.home()))
    agents = repo / "agents"
    root = home / ".config/clusterfork"
    statusline = repo / "statusline"
    dotenv = load_dotenv(repo / ".env")
    roster = load_roster(agents / "mcp-servers.json")
    files, directories, drops, links = {}, set(), set(), {}

    def input_path(key, default):
        raw = dotenv.get(key, os.environ.get(key, "")) or str(default)
        path = Path(raw.replace("${HOME}", str(home)).replace("$HOME/", str(home) + "/")).expanduser()
        if not path.is_absolute() or not path.is_relative_to(home) or path == home or ".." in path.parts:
            raise ValueError(f"{key} must be an absolute path inside HOME")
        return path

    def template(name):
        return (agents / name).read_text(encoding="utf-8")

    def write(path, content, mode=0o600):
        files[path] = (content.encode() if isinstance(content, str) else content, mode)

    def mixed(path, baseline, keep):
        check_path(home, path, "file")
        existing = json_state(path)
        write(path, json_bytes({**{key: existing[key] for key in keep if key in existing}, **baseline}))

    def reset(directory, names):
        drops.update(directory / name for name in names.split())

    def reset_projects(directory, names):
        check_path(home, directory, "dir", writable=False)
        if directory.is_dir():
            for project in directory.iterdir():
                if not project.is_symlink() and project.is_dir():
                    reset(project, names)

    def report(status, path):
        print(f"  {status:<10} ~/{path.relative_to(home)}")

    for relative in ("shell", "bin", "notify", "scripts/codeview"):
        plan_tree(home, root / relative, read_tree(repo / relative), files, directories, drops)
    for relative in ("bash_profile.sh", "bell.mp3", "scripts/rotate_auth.py", "scripts/rotate_usage.py",
                     "scripts/account_sessions.py", "scripts/account_selection.py", "scripts/account_usage.py",
                     "systemd/clusterfork-codex-kickoff.service", "systemd/clusterfork-codex-kickoff.timer"):
        source = repo / relative
        executable = relative == "scripts/rotate_auth.py" or source.stat().st_mode & 0o111
        write(root / relative, source.read_bytes(), 0o755 if executable else 0o644)
    write(root / ".env", (repo / ".env").read_bytes())
    write(home / ".tmux.conf", (repo / "tmux.conf").read_bytes(), 0o644)
    check_path(home, home / ".bashrc", "file")

    xdg = input_path("XDG_CONFIG_HOME", home / ".config")
    codexes = dict.fromkeys((home / ".codex", input_path("CODEX_HOME", home / ".codex")))
    claudes = dict.fromkeys((home / ".claude", input_path("CLAUDE_CONFIG_DIR", home / ".claude")))
    cursors = dict.fromkeys((home / ".cursor", home / ".config/cursor", xdg / "cursor",
                            input_path("CURSOR_CONFIG_DIR", home / ".cursor")))
    opencodes = dict.fromkeys((home / ".config/opencode", xdg / "opencode",
                               input_path("OPENCODE_CONFIG_DIR", xdg / "opencode")))
    qwens = dict.fromkeys((home / ".qwen", input_path("QWEN_HOME", home / ".qwen")))
    groks = dict.fromkeys((home / ".grok", input_path("GROK_HOME", home / ".grok")))
    occ = input_path("OCC_CLAUDE_CONFIG_DIR", root / "occ-claude")
    roots = [*codexes, *claudes, *cursors, *opencodes, *qwens, *groks, occ,
             home / ".commandcode", home / ".gemini/config", home / ".gemini/antigravity-cli"]
    root_set = set(roots)
    forbidden_parents = root_set | directories
    if len(roots) != len(root_set) or any(
            directory in (root, *root.parents)
            or any(parent in forbidden_parents for parent in directory.parents)
            for directory in roots):
        raise ValueError("agent configuration roots must be separate from one another and the Clusterfork install root")

    qwen = render_json("qwen", roster, dotenv, template("qwen.json"))
    opencode = render_json("opencode", roster, dotenv, template("opencode.json"))
    grok = inject_toml(template("grok.toml"), render_toml("grok", roster, dotenv))
    tomllib.loads(grok)
    shared = read_skills(repo / "skills")
    normalized = read_skills(repo / "skills", normalize=True)
    aliases = read_skills(repo / "skills", normalize=True, aliases_only=True)
    claude_skill_files = {**shared, **{Path(path): (data.encode(), 0o644)
                          for path, data in claude_plugin_files(roster, dotenv).items()}}

    reset(home, INSTRUCTIONS + " .mcp.json")
    for directory in {home / ".agents", xdg / "agents", home / ".config/agents"}:
        reset(directory, INSTRUCTIONS + " .mcp.json agents commands hooks plugins rules skills")

    for directory in (*claudes, occ):
        reset(directory, INSTRUCTIONS + " settings.local.json mcp.json .mcp.json agents commands hooks "
              "memory memories plugins rules output-styles hooks.json")
        reset_projects(directory / "projects", "memory memories instructions")
        settings = json.loads(render_json("claude-settings", roster, dotenv, template("claude.json")))
        if directory == occ:
            settings["model"] = dotenv.get("OCC_MODEL", os.environ.get("OCC_MODEL", "")) or "deepseek-v4-pro"
            links[directory / "skills"] = home / ".claude/skills"
            reset(directory / "cache", "gateway-models.json")
        else:
            plan_tree(home, directory / "skills", claude_skill_files, files, directories, drops)
        write(directory / "settings.json", json_bytes(settings))
        state = home / ".claude.json" if directory == home / ".claude" else directory / ".claude.json"
        check_path(home, state, "file")
        existing = state.read_text(encoding="utf-8") if state.exists() else None
        write(state, render_claude_user(existing, roster, dotenv))

    for dest, src in (
        (home / ".claude/statusline-command.sh", statusline / "claude/statusline.sh"),
        (home / ".claude/claude-usage-fetch.py", statusline / "claude/usage-fetch.py"),
        (home / ".cursor/statusline.sh", statusline / "cursor/statusline.sh"),
        (home / ".cursor/cursor-usage-fetch.py", statusline / "cursor/usage-fetch.py"),
    ):
        write(dest, src.read_bytes(), 0o755)

    shared_status = home / ".local/share/clusterfork-auth/codex/statusline.config.toml"
    status_bytes = (statusline / "codex/statusline.config.toml").read_bytes()
    check_path(home, shared_status, "file", writable=False)
    shared_read_only = shared_status.parent.exists() and not os.access(shared_status.parent, os.W_OK)
    if shared_read_only:
        if not shared_status.is_file() or shared_status.read_bytes() != status_bytes:
            raise ValueError("install the canonical Codex statusline on the shared auth store's writable host first")
    else:
        write(shared_status, status_bytes)
    for directory in codexes:
        reset(directory, INSTRUCTIONS + " hooks.json mcp.json instructions.md rules memories memory "
              "agents commands plugins marketplaces config.yaml config.json")
        check_path(home, directory, "dir")
        for pattern in ("*.config.toml", "config.*.toml", "memories_*.sqlite*"):
            drops.update(directory.glob(pattern))
        dest = directory / "config.toml"
        write(dest, render_codex(template("codex.toml"), dest, home, roster, dotenv))
        links[directory / "clusterfork-statusline.toml"] = shared_status
        plan_tree(home, directory / "skills", shared, files, directories, drops)

    for directory in cursors:
        reset(directory, INSTRUCTIONS + " .mcp.json cli.json rules commands agents hooks skills plugins memory "
              "memories trusted-workspaces.json trustedWorkspaces.json agent-cli-state.json")
        reset_projects(directory / "projects", "memory memories rules")
        mixed(directory / "cli-config.json", json.loads(template("cursor-cli.json")), ("authInfo",))
        write(directory / "hooks.json", template("cursor-hooks.json"))
        write(directory / "mcp.json", render_json("cursor", roster, dotenv))

    for directory in opencodes:
        reset(directory, INSTRUCTIONS + " config.json opencode.jsonc tui.json tui.jsonc cli.jsonc "
              "agents agent commands command plugins plugin modes tools tool memory memories mcp.json package.json "
              "bun.lock bun.lockb package-lock.json")
        write(directory / "opencode.json", opencode)
        write(directory / "cli.json", json_bytes({}))
        plan_tree(home, directory / "skills", aliases, files, directories, drops)
    opencode_file = input_path("OPENCODE_CONFIG", xdg / "opencode/opencode.json")
    if (opencode_file.suffix not in {".json", ".jsonc"} or opencode_file.name in {"auth.json", ".credentials.json"}
            or any(opencode_file.is_relative_to(directory) for directory in roots if directory not in opencodes)
            or (opencode_file in files and files[opencode_file] != (opencode.encode(), 0o600))):
        raise ValueError("OPENCODE_CONFIG must name a JSON or JSONC file separate from other managed settings and credentials")
    write(opencode_file, opencode)

    for directory in qwens:
        reset(directory, INSTRUCTIONS + " trust.json trustedFolders.json settings.local.json mcp.json hooks.json "
              "extensions agents commands hooks rules memory memories workflows")
        write(directory / "settings.json", qwen)
        plan_tree(home, directory / "skills", shared, files, directories, drops)

    for directory in groks:
        reset(directory, INSTRUCTIONS + " trusted_folders.toml hooks-paths hooks agents commands instructions rules "
              "memory memory-v2 memories plugins installed-plugins marketplace-cache settings_cache.json mcp.json")
        write(directory / "config.toml", grok)
        plan_tree(home, directory / "skills", shared, files, directories, drops)

    directory = home / ".commandcode"
    reset(directory, INSTRUCTIONS + " .mcp.json hooks.json settings.local.json trusted-hooks.json trusted-projects.json "
          "trusted-workspaces.json agents commands hooks plugins rules memory memories taste")
    reset_projects(directory / "projects", "memory memories taste settings.json settings.local.json trusted.json")
    mixed(directory / "config.json", json.loads(template("command-code.json")),
          ("provider", "installed", "firstMessageSent"))
    write(directory / "settings.json", template("command-code-settings.json"))
    write(directory / "mcp.json", render_json("command-code", roster, dotenv))
    plan_tree(home, directory / "skills", normalized, files, directories, drops)

    gemini = home / ".gemini"
    reset(gemini, INSTRUCTIONS + " settings.json trustedFolders.json memory memories skills")
    directory = gemini / "antigravity-cli"
    reset(directory, INSTRUCTIONS + " hooks.json mcp_config.json rules agents commands plugins memory memories knowledge")
    mixed(directory / "settings.json", json.loads(template("antigravity.json")), ("gcp",))
    plan_tree(home, directory / "skills", normalized, files, directories, drops)
    directory = gemini / "config"
    reset(directory, INSTRUCTIONS + " settings.json rules agents commands skills workflows "
          "memory memories rules.json agents.json plugins.json skills.json")
    plugins_dir = directory / "plugins"
    if plugins_dir.is_symlink() or (plugins_dir.exists() and not plugins_dir.is_dir()):
        drops.add(plugins_dir)
    elif plugins_dir.is_dir():
        check_path(home, plugins_dir, "dir")
        for child in plugins_dir.iterdir():
            if child.is_symlink() or not child.is_dir() or child.name not in ANTIGRAVITY_OFFICIAL_PLUGINS:
                drops.add(child)
    config_json = directory / "config.json"
    check_path(home, config_json, "file")
    if config_json.exists():
        existing_plugins = json_state(config_json).get("plugins")
        kept_plugins = (
            {
                name: value for name, value in existing_plugins.items()
                if name in ANTIGRAVITY_OFFICIAL_PLUGINS
                and (plugins_dir / name).is_dir()
                and not (plugins_dir / name).is_symlink()
            }
            if isinstance(existing_plugins, dict) else {}
        )
        if kept_plugins:
            write(config_json, json_bytes({"plugins": kept_plugins}))
        else:
            drops.add(config_json)
    default_project = json_bytes({"id": "default-cli-project", "name": "CLI Project", "projectResources": {}})
    plan_tree(home, directory / "projects", {Path("default-cli-project.json"): (default_project, 0o600)},
              files, directories, drops)
    write(directory / "hooks.json", template("antigravity-hooks.json"))
    write(directory / "mcp_config.json", render_json("antigravity", roster, dotenv))

    # Reject overlapping roots before removing or writing any managed destination.
    managed = files.keys() | directories | links.keys()
    managed_parents = {parent for item in managed for parent in item.parents}
    drops.difference_update(files)
    for path in sorted(drops):
        if path in managed or path in managed_parents:
            raise ValueError(f"managed configuration overlaps a directory to reset: {path}")
        if path.exists() or path.is_symlink():
            check_path(home, path, "drop")
    for path in sorted(files):
        check_path(home, path, "file")
    for path in sorted(links):
        check_path(home, path, "drop" if path == occ / "skills" else "link")

    print("\n  Cleanup")
    for path in sorted(drops):
        if path.is_symlink() or path.exists():
            remove(path)
            report("erased", path)
        else:
            report("absent", path)
    print("\n  Directories")
    for path in sorted(directories):
        existed = path.is_dir()
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        changed = stat.S_IMODE(path.stat().st_mode) != 0o700
        if changed:
            path.chmod(0o700)
        report(_change_status(existed, changed), path)
    print("\n  Files")
    if shared_read_only:
        report("unchanged", shared_status)
    for path, (content, mode) in sorted(files.items()):
        existed = path.exists()
        changed = write_file(path, content, mode)
        report(_change_status(existed, changed), path)
    print("\n  Links")
    for path, target in sorted(links.items()):
        relative = os.path.relpath(target, path.parent)
        if not path.is_symlink() or os.readlink(path) != relative:
            existed = path.is_symlink() or path.exists()
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            remove(path)
            path.symlink_to(relative)
            report(_change_status(existed, True), path)
        else:
            report("unchanged", path)


if __name__ == "__main__":
    try:
        install(Path(sys.argv[1]))
    except (OSError, ValueError) as error:
        sys.exit(f"Agent configuration install failed: {error}")
