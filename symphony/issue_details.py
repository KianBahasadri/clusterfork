"""Read-only Linear issue context and authenticated file access for the web UI."""

import asyncio
from html import escape, unescape
from pathlib import Path, PurePosixPath
import re
import subprocess
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from emoji import emojize, is_emoji
import mistune
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound

from .services import ISSUE_ID
from .execution import redact


USER = "name displayName avatarUrl url"
REFERENCE = "identifier title url state { name type color }"
REACTIONS = "emoji user { name } externalUser { name }"
CONNECTIONS = {
    "labels": "name color",
    "subscribers": USER,
    "children": REFERENCE,
    "relations": "type issue { " + REFERENCE + " } relatedIssue { " + REFERENCE + " }",
    "inverseRelations": "type issue { " + REFERENCE + " } relatedIssue { " + REFERENCE + " }",
    "attachments": """id title subtitle url createdAt
        creator { name } externalUserCreator { name }""",
    "documents": "id title url content",
    "releases": "name version url",
    "comments": """id body createdAt updatedAt editedAt parentId quotedText resolvedAt url
        user { """ + USER + """ } externalUser { name } botActor { name }
        resolvingUser { name } reactions { """ + REACTIONS + " }",
    "history": """id createdAt actor { name } botActor { name }
        updatedDescription fromTitle toTitle
        fromAssignee { name } toAssignee { name }
        fromDelegate { name } toDelegate { name }
        fromPriority toPriority fromEstimate toEstimate
        fromTeam { name } toTeam { name }
        fromParent { identifier title } toParent { identifier title }
        fromState { name } toState { name }
        fromCycle { name number } toCycle { name number }
        fromProject { name } toProject { name }
        fromProjectMilestone { name } toProjectMilestone { name }
        fromDueDate toDueDate archived trashed autoClosed autoArchived
        fromSlaStartedAt toSlaStartedAt fromSlaBreachesAt toSlaBreachesAt fromSlaType toSlaType
        attachment { title url } addedLabels { name color } removedLabels { name color }
        relationChanges { identifier type }""",
}
STATE_TYPE_ORDER = {"triage": 0, "backlog": 1, "unstarted": 2, "started": 3, "completed": 4, "canceled": 5}
FIELDS = """id identifier title url description priority priorityLabel estimate dueDate
    createdAt updatedAt startedAt completedAt canceledAt archivedAt snoozedUntilAt
    slaStartedAt slaBreachesAt slaType branchName previousIdentifiers
    state { id name type color }
    team { id name key states(first: 100) { nodes { id name type color position archivedAt } } }
    creator { """ + USER + " } assignee { " + USER + " } delegate { " + USER + """ }
    project { id name icon url }
    cycle { name number startsAt endsAt }
    projectMilestone { name targetDate description }
    parent { """ + REFERENCE + " } reactions { " + REACTIONS + " }"


def asset_url(url):
    if url.startswith("https://uploads.linear.app/"):
        return "/api/linear-asset?" + urlencode({"url": url})
    return url


REPO_FILE_LIMIT = 128 * 1024
REPO_FILE_LINE_LIMIT = 4000
LINE_ANCHOR = re.compile(r"L([1-9][0-9]{0,5})(?:-L([1-9][0-9]{0,5}))?")
FILE_SYMBOL = re.compile(r"^\s*(?:(?:export|default|public|pub|async)\s+)*(?:def|class|function|func|fn|"
                         r"interface|struct|enum|type)\s+([A-Za-z_$][\w$]*)\b")
CODE_LEXERS = {
    "py": "python", "python": "python", "js": "javascript", "mjs": "javascript", "cjs": "javascript",
    "javascript": "javascript", "jsx": "jsx", "ts": "typescript", "tsx": "tsx", "typescript": "typescript",
    "json": "json", "yaml": "yaml", "yml": "yaml", "html": "html", "css": "css", "sh": "bash", "bash": "bash",
    "go": "go", "rs": "rust", "rust": "rust", "sql": "sql", "md": "markdown", "markdown": "markdown",
}


def highlighted_code(source, language):
    if language not in CODE_LEXERS:
        return None
    try:
        lexer = get_lexer_by_name(CODE_LEXERS[language], stripnl=False, ensurenl=False)
        return highlight(source, lexer, HtmlFormatter(nowrap=True, classprefix="tok-"))
    except (ClassNotFound, RecursionError):
        return None


def safe_repo_path(value):
    if (not isinstance(value, str) or not 0 < len(value) <= 1024 or "\\" in value
            or any(ord(character) < 32 for character in value)):
        raise ValueError("Enter a valid repository file path.")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in value.split("/")):
        raise ValueError("Enter a path inside the enrolled checkout.")
    for part in path.parts:
        name = part.lower()
        if (name.startswith(".env") or name in {".git", ".ssh", ".gnupg", ".kube", ".aws", ".npmrc", ".netrc", ".pgpass"}
                or re.search(r"(?:^|[._-])(?:secrets?|credentials?|id_rsa|id_ed25519)(?:[._-]|$)", name)
                or name.endswith((".pem", ".key", ".p12", ".pfx", ".keystore"))):
            raise ValueError("Credential, secret and Git-internal paths are unavailable.")
    return path


class IssueMarkdown(mistune.HTMLRenderer):
    def __init__(self, *, repo_roots=None, outline=None):
        super().__init__(escape=True)
        self.repo_roots = repo_roots or {}
        self.outline = outline

    def image(self, text, url, title=None):
        return super().image(text, asset_url(url), title)

    def link(self, text, url, title=None):
        if self.repo_roots and url.lower().startswith("file:"):
            try:
                parsed = urlsplit(url)
                if parsed.netloc or parsed.query:
                    raise ValueError("Expected a local checkout path.")
                path = Path(unquote(parsed.path, errors="strict"))
                repo, root = next((item for item in self.repo_roots.items() if path.is_relative_to(item[1])), (None, None))
                if repo is None:
                    raise ValueError("Expected an enrolled checkout path.")
                relative = safe_repo_path(path.relative_to(root).as_posix())
                anchor = LINE_ANCHOR.fullmatch(parsed.fragment)
                if parsed.fragment and not anchor:
                    raise ValueError("Invalid line anchor.")
                lines = ""
                if anchor:
                    first, last = anchor.groups()
                    if last and int(last) < int(first):
                        raise ValueError("Invalid line range.")
                    lines = f' data-line-start="{first}" data-line-end="{last or first}"'
                label = f' title="{escape(title, quote=True)}"' if title else ""
                return (f'<a href="#" data-repo-file="{escape(str(relative), quote=True)}" '
                        f'data-file-repo="{escape(repo, quote=True)}"{lines}{label}>{text}</a>')
            except ValueError:
                pass
        return super().link(text, asset_url(url), title)

    def heading(self, text, level, **attrs):
        if self.outline is not None:
            identifier = f"repo-file-heading-{len(self.outline) + 1}"
            label = unescape(re.sub(r"<[^>]*>", "", text)).strip()
            self.outline.append({"label": label, "id": identifier, "level": level})
            attrs["id"] = identifier
        return super().heading(text, level, **attrs)

    def block_code(self, code, info=None):
        if self.outline is not None and info and info.strip():
            if (rendered := highlighted_code(code, info.split()[0].lower())) is not None:
                return f"<pre><code>{rendered}</code></pre>\n"
        return super().block_code(code, info)

    def table_cell(self, text, align=None, head=False):
        tag = "th" if head else "td"
        attrs = self.render_attrs({"class": "table-align-" + align}) if align else ""
        return f"<{tag}{attrs}>{text}</{tag}>\n"


def markdown_renderer(**kwargs):
    return mistune.create_markdown(renderer=IssueMarkdown(**kwargs), plugins=["table", "strikethrough", "task_lists", "url"])


markdown = markdown_renderer()


def coordinator_markdown(text, repo_roots=None):
    if repo_roots and "file:" in text.lower():
        return markdown_renderer(repo_roots=repo_roots)(text)
    return markdown(text)


def read_repo_file(repo_root, raw_path, *, data_root):
    relative = safe_repo_path(raw_path)
    try:
        mount = data_root.resolve(strict=True)
        checkout = repo_root.relative_to(data_root)
        root = mount / checkout
        file_path = checkout / relative
        path = mount / file_path
        git_dir = root / ".git"
        if (path.resolve(strict=True) != path or not path.is_file()
                or any((mount / part).is_symlink() for part in (file_path, *file_path.parents))
                or git_dir.is_symlink() or not git_dir.is_dir()):
            raise ValueError("Only regular repository files are available.")

        def git_read(*args):
            return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True, timeout=3).stdout

        blob = git_read("rev-parse", "--verify", "HEAD:" + str(relative)).decode("ascii").strip()
        if int(git_read("cat-file", "-s", blob)) > REPO_FILE_LIMIT:
            raise ValueError("This file exceeds the 128 KiB preview limit.")
        text = git_read("cat-file", "blob", blob).decode("utf-8")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        raise ValueError("The file is unavailable in the committed checkout.") from None
    except UnicodeError:
        raise ValueError("Only UTF-8 text files can be previewed.") from None
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text):
        raise ValueError("Only text files can be previewed.")
    if (redact(text) != text or " PRIVATE KEY-----" in text
            or re.search(r"(?im)^\s*kind:\s*Secret\s*$", text)):
        raise ValueError("This file contains credential or secret material.")
    source = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = source.removesuffix("\n").split("\n")
    if len(lines) > REPO_FILE_LINE_LIMIT:
        raise ValueError("This file exceeds the 4,000-line preview limit.")
    language = relative.suffix.lstrip(".").lower() or "text"
    outline = []
    result = {"path": str(relative), "text": text, "language": language, "outline": outline, "kind": "code"}
    if language in {"md", "markdown"}:
        result.update(kind="markdown", html=markdown_renderer(outline=outline)(text))
    else:
        if (markup := highlighted_code(source, language)) is not None:
            colored_lines = markup.removesuffix("\n").split("\n")
            if len(colored_lines) == len(lines):
                result["codeHtml"] = colored_lines
        for number, line in enumerate(lines, 1):
            if match := FILE_SYMBOL.match(line):
                outline.append({"label": match[1], "line": number})
    return result


async def issue_details(linear, identifier):
    if not ISSUE_ID.fullmatch(identifier):
        raise ValueError("Use a Linear issue ID such as KIAN-1077.")
    collections = "\n".join(
        name + "(first: 50) { nodes { " + fields + " } pageInfo { endCursor hasNextPage } }"
        for name, fields in CONNECTIONS.items()
    )
    data = await linear.query(
        "query($id: String!) { issue(id: $id) { " + FIELDS + collections + " } }", id=identifier,
    )
    issue = data["issue"]
    if issue is None:
        raise ValueError(f"Linear issue {identifier} is unavailable.")

    async def collect(name, fields):
        connection = issue[name]
        nodes = list(connection["nodes"])
        while connection["pageInfo"]["hasNextPage"]:
            page = await linear.query(
                "query($id: String!, $after: String!) { issue(id: $id) { " + name
                + "(first: 50, after: $after) { nodes { " + fields
                + " } pageInfo { endCursor hasNextPage } } } }",
                id=identifier, after=connection["pageInfo"]["endCursor"],
            )
            connection = page["issue"][name]
            nodes.extend(connection["nodes"])
        issue[name] = nodes

    await asyncio.gather(*(collect(name, fields) for name, fields in CONNECTIONS.items()))
    issue["descriptionHtml"] = markdown(issue["description"] or "")
    for comment in issue["comments"]:
        comment["bodyHtml"] = markdown(comment["body"] or "")
    for document in issue["documents"]:
        document["contentHtml"] = markdown(document["content"] or "")
    for attachment in issue["attachments"]:
        attachment["url"] = asset_url(attachment["url"])
    if issue["project"]:
        glyph = emojize(issue["project"]["icon"] or "", language="alias")
        issue["project"]["icon"] = glyph if is_emoji(glyph) else ""
    team = issue.get("team")
    if isinstance(team, dict):
        raw_states = (team.get("states") or {}).get("nodes") if isinstance(team.get("states"), dict) else team.get("states")
        states = []
        if isinstance(raw_states, list):
            for node in raw_states:
                if not isinstance(node, dict) or node.get("archivedAt"):
                    continue
                if isinstance(node.get("id"), str) and isinstance(node.get("name"), str):
                    states.append({
                        "id": node["id"],
                        "name": node["name"],
                        "type": node.get("type") or "",
                        "color": node.get("color") or "",
                        "position": node.get("position") if isinstance(node.get("position"), (int, float)) else 0,
                    })
            states.sort(key=lambda item: (STATE_TYPE_ORDER.get(item["type"], 99), item["position"], item["name"]))
        team["states"] = states
    return issue


class AssetRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ValueError("Linear files must use HTTPS.")
        redirected = super().redirect_request(request, fp, code, msg, headers, newurl)
        if redirected:
            redirected.remove_header("Authorization")
        return redirected


def open_asset(token, url, byte_range=None):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname != "uploads.linear.app"
            or parsed.username or parsed.password or parsed.port not in {None, 443}):
        raise ValueError("Expected a Linear upload URL.")
    headers = {"Authorization": token}
    if byte_range:
        headers["Range"] = byte_range
    return build_opener(AssetRedirect()).open(Request(url, headers=headers), timeout=20)
