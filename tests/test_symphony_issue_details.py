"""Issue context pagination, Markdown safety, and Linear upload authorization."""

from copy import deepcopy
from html import unescape
from io import BytesIO
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request

from symphony.__main__ import Handler, Symphony
from symphony.issue_details import (
    AssetRedirect, CONNECTIONS, asset_url, coordinator_markdown, highlighted_code, issue_details, markdown,
    open_asset, read_repo_file,
)


UPLOAD = "https://uploads.linear.app/workspace/file/screenshot.png"


class RepoFileTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data_root = Path(temporary.name) / "data"
        self.root = self.data_root / "repos/owner/repo"
        for path, data in {
            "app.py": b"class Service:\n    def run(self):\n        return 42\n",
            "src/nested.py": b"answer = 42\n",
            "Guide.md": b"# Getting started\n\n## Run it\n\n<script>unsafe</script>\n\n"
                        b"```python\nprint('<example>')\n```\n",
            "example.py": "\r\ndef hello():\r\n    return '''<script>\r\ncafé</script>'''\r\n\r\n".encode(),
            ".env": b"KEY=fixture-untracked-or-committed-secret",
            "private-key.pem": b"fixture key",
            "manifest.yaml": b"kind: Secret\ndata:\n  token: fixture\n",
            "binary": b"ascii\x00data",
            "large": b"a" * (128 * 1024 + 1),
        }.items():
            file = self.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        (self.root.parent / "outside.txt").write_text("outside")
        (self.root / "symlink.txt").symlink_to(self.root.parent / "outside.txt")
        for args in (("init", "--quiet"), ("add", "-A"), ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                     "commit", "--quiet", "-m", "Fixture")):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, timeout=5)
        (self.root / "untracked.txt").write_text("Untracked")

    def app(self, data_root):
        runner = SimpleNamespace(directory=data_root, repo_dir=lambda repo: data_root / "repos" / repo)
        return SimpleNamespace(repos={"owner/repo": []}, runner=runner)

    def test_coordinator_renders_only_safe_enrolled_links_with_valid_anchors(self):
        root = self.root.as_uri()
        source = (f"[code]({root}/app.py#L2-L3) [outside]({root}/../outside.txt) "
                  f"[secret]({root}/.env) [wrong]({root}/Guide.md#L3-L2) "
                  "[unmapped](file:///tmp/another-repo/README.md) [web](https://example.test)")
        result = coordinator_markdown(source, {"owner/repo": self.root})
        self.assertIn('data-repo-file="app.py" data-file-repo="owner/repo" data-line-start="2" data-line-end="3"', result)
        self.assertEqual(result.count("data-repo-file="), 1)
        self.assertEqual(result.count('href="#harmful-link"'), 4)
        self.assertIn('href="https://example.test"', result)

    async def test_endpoint_rejects_unenrolled_paths_secrets_symlinks_and_untracked_files(self):
        app = self.app(self.data_root)
        with self.assertRaisesRegex(ValueError, "enrolled repository"):
            await Symphony.repo_file(app, "unknown/repo", "app.py")
        for path in ("../outside.txt", str(self.root / "app.py"), ".env", ".git/config", "symlink.txt", "untracked.txt",
                     "private-key.pem", "manifest.yaml", "binary", "large"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                await Symphony.repo_file(app, "owner/repo", path)
        (self.root / "app.py").write_text("Uncommitted contents")
        code = await Symphony.repo_file(app, "owner/repo", "app.py")
        self.assertEqual(code["text"], "class Service:\n    def run(self):\n        return 42\n")
        self.assertEqual(code["outline"], [{"label": "Service", "line": 1}, {"label": "run", "line": 2}])
        document = read_repo_file(self.root, "Guide.md", data_root=self.data_root)
        self.assertEqual([item["label"] for item in document["outline"]], ["Getting started", "Run it"])
        self.assertIn('id="repo-file-heading-2"', document["html"])
        self.assertNotIn("<script>", document["html"])
        self.assertIn('class="tok-s', document["html"])

    def test_code_tokens_preserve_lines_whitespace_and_escape_source(self):
        file = read_repo_file(self.root, "example.py", data_root=self.data_root)
        colors = file["codeHtml"]
        self.assertEqual([unescape(re.sub(r"<[^>]*>", "", line)) for line in colors], file["text"].splitlines())
        self.assertEqual(file["outline"], [{"label": "hello", "line": 2}])
        self.assertIn('class="tok-k"', colors[1])
        self.assertIn('&lt;script&gt;', colors[2])
        self.assertIn('class="tok-s', colors[3])
        self.assertNotIn("<script>", "".join(colors))

    def test_common_repo_languages_have_highlighting(self):
        samples = {
            "js": "const answer = 42;", "ts": "const answer: number = 42;", "json": '{"answer": 42}',
            "yaml": "answer: 42", "html": "<strong>answer</strong>", "css": "p { color: #123456; }",
            "sh": "echo 'answer'", "go": "func answer() int { return 42 }",
            "rs": "fn answer() -> i32 { 42 }", "sql": "SELECT 42;", "md": "# Answer\n",
        }
        for language, source in samples.items():
            with self.subTest(language=language):
                self.assertIn('class="tok-', highlighted_code(source, language))

    async def test_endpoint_allows_a_symlinked_mount_above_data_and_rejects_links_inside(self):
        parent = self.data_root.parent
        mount = parent / "mount"
        mount.symlink_to(parent, target_is_directory=True)
        app = self.app(mount / self.data_root.name)
        self.assertEqual((await Symphony.repo_file(app, "owner/repo", "src/nested.py"))["text"], "answer = 42\n")

        source = self.root / "src"
        renamed = source.rename(self.root / "real-src")
        source.symlink_to(renamed, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "regular repository files"):
            await Symphony.repo_file(app, "owner/repo", "src/nested.py")

        owner = self.root.parent
        outside = owner.rename(parent / "other-owner")
        owner.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "regular repository files"):
            await Symphony.repo_file(app, "owner/repo", "app.py")


class IssueDetailsTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_context_paginates_every_collection_and_renders_markdown(self):
        issue = {
            "description": "# Context\n\n**Description**",
            "project": {"id": "project", "name": "Project", "icon": ":house_with_garden:"},
            "team": {
                "id": "team", "name": "Kian", "key": "KIAN",
                "states": {"nodes": [
                    {"id": "s-done", "name": "Done", "type": "completed", "color": "#5e6ad2", "position": 0, "archivedAt": None},
                    {"id": "s-arch", "name": "Old", "type": "backlog", "color": "#000", "position": 0, "archivedAt": "2026-01-01"},
                    {"id": "s-back", "name": "Backlog", "type": "backlog", "color": "#bec2c8", "position": 1, "archivedAt": None},
                ]},
            },
            **{name: {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": name}}
               for name in CONNECTIONS},
        }
        pages = {name: [{"id": name}] for name in CONNECTIONS}
        pages["comments"] = [{"body": "*Reply*"}]
        pages["documents"] = [{"content": "Document **content**"}]
        pages["attachments"] = [{"url": UPLOAD}]

        async def query(text, **variables):
            self.assertNotIn("mutation", text)
            self.assertEqual(variables["id"], "KIAN-1077")
            if "after" not in variables:
                return {"issue": deepcopy(issue)}
            name = variables["after"]
            self.assertIn(name + "(first: 50, after: $after)", text)
            return {"issue": {name: {
                "nodes": pages[name], "pageInfo": {"hasNextPage": False, "endCursor": None},
            }}}

        linear = SimpleNamespace(query=AsyncMock(side_effect=query))
        context = await issue_details(linear, "KIAN-1077")
        self.assertEqual(linear.query.await_count, len(CONNECTIONS) + 1)
        self.assertIn("<strong>Description</strong>", context["descriptionHtml"])
        self.assertIn("<em>Reply</em>", context["comments"][0]["bodyHtml"])
        self.assertIn("<strong>content</strong>", context["documents"][0]["contentHtml"])
        self.assertEqual(context["project"]["icon"], "🏡")
        self.assertEqual(context["attachments"][0]["url"], asset_url(UPLOAD))
        self.assertEqual(context["children"], [{"id": "children"}])
        self.assertEqual([s["id"] for s in context["team"]["states"]], ["s-back", "s-done"])

    async def test_invalid_and_missing_issues_are_reported(self):
        linear = SimpleNamespace(query=AsyncMock(return_value={"issue": None}))
        for identifier in ("", "kian-1", "../secrets", "KIAN-1\n"):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                await issue_details(linear, identifier)
        linear.query.assert_not_called()
        with self.assertRaisesRegex(ValueError, "unavailable"):
            await issue_details(linear, "KIAN-1077")

    def test_markdown_formats_context_and_escapes_active_content(self):
        html = markdown(
            "# Heading\n\n<script>alert(1)</script>\n\n"
            '[bad](javascript:alert%281%29)\n\n<img src=x onerror=alert(1)>\n\n'
            f'![Screenshot]({UPLOAD}?width=900&height=600 "Preview")\n\n'
            f"[Download]({UPLOAD})\n\n"
            "- [x] Complete\n\n~~Removed~~\n\n"
            "| First | Second |\n| :---: | ---: |\n| A | B |"
        )
        self.assertIn("<h1>Heading</h1>", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;script", html)
        self.assertIn('href="#harmful-link"', html)
        self.assertIn('src="/api/linear-asset?url=', html)
        self.assertIn('href="/api/linear-asset?url=', html)
        self.assertIn('type="checkbox"', html)
        self.assertIn("<del>Removed</del>", html)
        self.assertIn("<table>", html)
        self.assertIn('class="table-align-center"', html)
        self.assertNotIn("style=", html)
        proxied = asset_url(UPLOAD)
        self.assertEqual(parse_qs(urlsplit(proxied).query)["url"], [UPLOAD])
        self.assertEqual(asset_url("https://example.com/image.png"), "https://example.com/image.png")

    def test_markdown_chat_links_and_unsafe_content(self):
        html = markdown(
            "[Linear](https://linear.app/acme/issue/KIAN-1077) "
            "[CI](https://github.com/acme/project/actions/runs/123) "
            "[docs](../docs/symphony.md)\n\n"
            "**In Progress**\n\n"
            "<script>alert(1)</script> [bad](javascript:alert%281%29)"
        )
        self.assertIn('href="https://linear.app/acme/issue/KIAN-1077"', html)
        self.assertIn('href="https://github.com/acme/project/actions/runs/123"', html)
        self.assertIn('href="../docs/symphony.md"', html)
        self.assertIn("<strong>In Progress</strong>", html)
        self.assertEqual(html.count("<p>"), 3)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn('<a href="javascript:', html)


class IssueHttpTests(unittest.TestCase):
    def test_issue_http_cache_is_private_and_versioned_and_never_caches_errors(self):
        updated = "2026-11-20T12:00:00Z"
        for revision, failure, expected in [
            (updated, False, "private, max-age=31536000, immutable"),
            ("older-version", False, "private, max-age=60"),
            (None, False, "private, max-age=60"),
            (updated, True, "no-store"),
        ]:
            with self.subTest(revision=revision, failure=failure):
                params = {"id": "KIAN-1077"}
                if revision is not None:
                    params["updated"] = revision
                handler = object.__new__(Handler)
                handler.path = "/api/issue?" + urlencode(params)
                handler.server = SimpleNamespace(app=SimpleNamespace(linear=object()))
                handler.wfile = BytesIO()
                handler.send_response = Mock()
                handler.send_header = Mock()
                handler.end_headers = Mock()
                handler.run_async = Mock(return_value={"updatedAt": updated})
                if failure:
                    handler.run_async.side_effect = RuntimeError("Linear unavailable")
                with patch("symphony.__main__.issue_details", new=Mock(return_value=object())):
                    handler.do_GET()
                headers = dict(call.args for call in handler.send_header.call_args_list)
                self.assertEqual(headers["Cache-Control"], expected)
                handler.send_response.assert_called_once_with(503 if failure else 200)

    def test_asset_access_is_limited_to_https_linear_uploads(self):
        with patch("symphony.issue_details.build_opener") as opener:
            for url in ("http://uploads.linear.app/file", "https://example.com/file",
                        "https://uploads.linear.app.evil/file", "file:///etc/passwd",
                        "https://user:password@uploads.linear.app/file",
                        "https://uploads.linear.app:8443/file"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    open_asset("fixture-token", url)
            opener.assert_not_called()
            open_asset("fixture-token", UPLOAD, "bytes=10-20")
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, UPLOAD)
            self.assertEqual(request.get_header("Authorization"), "fixture-token")
            self.assertEqual(request.get_header("Range"), "bytes=10-20")

    def test_redirects_drop_the_linear_key_and_reject_http(self):
        request = Request(UPLOAD, headers={"Authorization": "fixture-token", "Range": "bytes=0-9"})
        redirect = AssetRedirect()
        redirected = redirect.redirect_request(request, None, 302, "Found", {}, "https://cdn.example.com/file")
        self.assertIsNone(redirected.get_header("Authorization"))
        self.assertEqual(redirected.get_header("Range"), "bytes=0-9")
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            redirect.redirect_request(request, None, 302, "Found", {}, "http://cdn.example.com/file")

    def test_http_asset_response_streams_ranges_without_exposing_credentials(self):
        response = BytesIO(b"partial")
        response.status = 206
        response.headers = {
            "Content-Type": "image/png", "Content-Length": "7",
            "Content-Range": "bytes 10-16/100", "Accept-Ranges": "bytes",
        }
        handler = object.__new__(Handler)
        handler.server = SimpleNamespace(app=SimpleNamespace(linear=SimpleNamespace(token="fixture-token")))
        handler.headers = {"Range": "bytes=10-16"}
        handler.wfile = BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        with patch("symphony.__main__.open_asset", return_value=response) as opener:
            handler.linear_asset(UPLOAD)
        opener.assert_called_once_with("fixture-token", UPLOAD, "bytes=10-16")
        handler.send_response.assert_called_once_with(206)
        headers = dict(call.args for call in handler.send_header.call_args_list)
        self.assertEqual(headers["Content-Range"], "bytes 10-16/100")
        self.assertIn("sandbox", headers["Content-Security-Policy"])
        self.assertNotIn("fixture-token", str(headers))
        self.assertEqual(handler.wfile.getvalue(), b"partial")
