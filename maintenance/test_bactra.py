"""Offline tests using synthetic HTML and disposable local repositories."""

from contextlib import ExitStack
from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import collect
import discovery
import fetch
import refresh

BLOG = b"""<title>Three-Toed Sloth</title><h3 class="title">First</h3>
<p>Text</p><span class="posted"><a href="http://bactra.org/weblog/000123.html">permanent link</a></span>
<a href="http://bactra.org/weblog/316.html">Previous</a>
<a href="http://bactra.org/weblog/2004/01/03/">Calendar</a>
<a href="https://example.com/offsite.html">External</a></html>"""
NOTE = b"""<title>Notebooks: an old page</title><p>Original text.</p>
<a href="http://bactra.org/notebooks/one.html">permanent link for this
note</a></html>"""
REVIEW = b"<title>The Bactra Review</title><h1>Review</h1><p>Old HTML without a closing tag."


class DiscoveryTest(unittest.TestCase):
    def test_absolute_relative_and_index_aliases(self):
        for href in ("http://bactra.org/notebooks/", "../notebooks/index.html#top",
                     "https://www.bactra.org/notebooks"):
            self.assertEqual(discovery.canonical("/weblog/", href), "/notebooks/")
        self.assertEqual(discovery.canonical("/weblog/2004/", "../../sloth/fig.png"),
                         "/sloth/fig.png")

    def test_untrusted_or_duplicate_routes(self):
        for url in ("javascript:alert(1)", "mailto:abc@example.com", "//bactra.org.evil/test.html",
                    "https://bactra.org@evil.org/secret.html", "/admin/x.html", "/config/",
                    "/backup/index.html", "/.git/config", "//other.example.com/notes/",
                    "/notebooks/a.html?thing=1", "/weblog/2003/03/02/", "/notebooks/x.rss",
                    "/maintenance/other.html", "/mathjax/bundle.js", "/%2e%2e/file.html"):
            with self.subTest(url=url):
                self.assertIsNone(discovery.canonical("/", url))

    def test_annual_entries_and_neighbors(self):
        self.assertEqual(discovery.links("/weblog/2003/", BLOG),
                         {"/weblog/000123.html", "/weblog/316.html"})
        self.assertEqual(discovery.permalinks("/weblog/2003/", BLOG), {"/weblog/000123.html"})
        self.assertEqual(discovery.permalinks("/weblog/", BLOG.replace(b"000123", b"cat_statcomp")),
                         {"/weblog/cat_statcomp.html"})

    def test_notebook_listing(self):
        html = b'<dt><a href="http://bactra.org/notebooks/one.html">One</a>'
        self.assertEqual(discovery.notebooks(html), {"/notebooks/one.html"})
        self.assertFalse(discovery.valid("/notebooks/", "text/html", html))

    def test_old_formats(self):
        self.assertTrue(discovery.valid("/weblog/2003/", "text/html", BLOG))
        self.assertTrue(discovery.valid("/reviews/something/", "text/html", REVIEW))
        self.assertTrue(discovery.valid("/notebooks/one.html", "text/html; charset=utf-8", NOTE))
        self.assertTrue(discovery.valid("/research/cv.pdf", "application/pdf", b"%PDF-1.4"))
        self.assertFalse(discovery.valid("/research/cv.pdf", "text/html", BLOG))
        self.assertFalse(discovery.valid("/weblog/2003/", "text/html", b"<title>No posts</title>"))
        for error in (b"Site not found", b"Wayback Machine", b"404 Not Found", b"Just a moment"):
            self.assertFalse(discovery.valid("/any.html", "text/html", b"<title>"+error+b"</title>"))

    def test_missing_annual_index(self):
        children = list(collect.children(None, None, "/weblog/2004/", {"status": 404}))
        self.assertEqual(len(children), 12)
        self.assertIn("/weblog/2004/12/", children)

    def test_early_bulletin_articles_without_title_tag(self):
        article = b"<h1>Title</h1>\r<h2>Subtitle</h2>\r<h4>By Cosma Shalizi</h4>\r<P>Text"
        url = "/bulletin/article.html"
        self.assertTrue(discovery.valid(url, "text/html", article))
        self.assertFalse(discovery.valid(url, "text/html", article.replace(b"Shalizi", b"")))
        self.assertFalse(discovery.valid(url, "text/html", b"<h1>404 Not Found</h1>"))
        self.assertFalse(discovery.valid("/notebooks/one.html", "text/html", article))

    def test_posts_and_notes_must_identify_themselves(self):
        for url, other, body in (("/weblog/000123.html", "/weblog/316.html", BLOG),
                                 ("/notebooks/one.html", "/notebooks/two.html", NOTE)):
            with self.subTest(url=url):
                self.assertTrue(discovery.valid(url, "text/html", body))
                self.assertFalse(discovery.valid(other, "text/html", body))
                self.assertFalse(discovery.valid(url, "text/html", body.split(b"</html>")[0]))


class TransferTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / ".git/bactra"
        self.state.mkdir(parents=True)
        self.name = "/notebooks/one.html"
        self.local = self.root / "notebooks/one.html"
        self.local.parent.mkdir()
        self.local.write_bytes(NOTE)
        self.client = unittest.mock.Mock()
        self.record = dict(status=200, type="text/html", sha256=fetch.digest(NOTE), etag='"one"')

    def test_validators_bound_to_bytes(self):
        self.assertEqual(collect.cached_headers(self.local, self.record), {"If-None-Match": '"one"'})
        self.client.get.return_value = 304, {}, b""
        saved = collect.request(self.client, self.root, self.state, self.name, self.record)
        self.assertEqual(saved["status"], 304)
        self.assertEqual(collect.saved_body(self.root, self.state, self.name, saved), NOTE)
        self.local.write_bytes(b"edited")
        self.assertEqual(collect.cached_headers(self.local, self.record), {})
        with self.assertRaises(RuntimeError):
            collect.request(self.client, self.root, self.state, self.name, self.record)

    def test_errors_leave_old_page_alone(self):
        for response in [(404, {}, b""), (200, {"content-type": "text/html"}, b"bad"),
                         (301, {"location": "http://example.com/"}, b"")]:
            self.client.get.return_value = response
            row = collect.request(self.client, self.root, self.state, self.name, self.record)
            self.assertNotIn("sha256", row)
            self.assertFalse(row.get("target"))
            self.assertEqual(self.local.read_bytes(), NOTE)

    def test_changed_source_is_staged(self):
        body = NOTE.replace(b"Original", b"Revised")
        self.client.get.return_value = 200, {"content-type": "text/html"}, body
        row = collect.request(self.client, self.root, self.state, self.name, self.record)
        self.assertEqual(self.local.read_bytes(), NOTE)
        self.assertEqual(collect.saved_body(self.root, self.state, self.name, row), body)
        (self.state / "incoming/notebooks/one.html").write_bytes(b"damaged")
        with self.assertRaises(RuntimeError):
            collect.saved_body(self.root, self.state, self.name, row)

    def test_interrupted_journal(self):
        file = self.state / "progress.jsonl"
        line = json.dumps([self.name, self.record]) + "\n"
        file.write_text(line + '["/notebooks/incomplete')
        self.assertEqual(collect.replay(self.state), {self.name: self.record})
        self.assertEqual(file.read_text(), line)

    def test_destination_escape(self):
        with self.assertRaises(ValueError):
            collect.page_path(self.root, "/../other.html")
        (self.root / "link").symlink_to(self.root.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            collect.page_path(self.root, "/link/other.html")

    @patch("fetch.time.sleep")
    @patch("fetch.http.client.HTTPSConnection")
    def test_robots_and_retries(self, connect, sleep):
        def response(status, body, **headers):
            result = unittest.mock.Mock()
            result.status, result.length = status, len(body)
            result.read.return_value = body
            result.getheaders.return_value = headers.items()
            return result
        robots = response(200, b"User-agent: *\nCrawl-delay: 15\nDisallow: /private/\n")
        limit = response(429, b"", **{"Retry-After": "125"})
        good = response(200, NOTE)
        connect.return_value.getresponse.side_effect = [robots, limit, good]
        client = fetch.Client(self.state)
        self.assertEqual(client.delay, 15)
        with self.assertRaises(ValueError):
            client.get("/private/doc.html")
        self.assertEqual(client.get(self.name)[2], NOTE)
        self.assertGreater(sleep.call_args.args[0], 120)
        self.assertEqual(connect.return_value.request.call_count, 3)


class PublicationTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        top = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.repo = top / "test"
        self.repo.mkdir()
        self.backup = top / "backup"
        self.state = self.repo / ".git/bactra"
        self.remote = top / "fake.git"
        stack.enter_context(patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.org",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.org",
        }))
        stack.enter_context(patch.object(refresh, "ROOT", self.repo))
        stack.enter_context(patch.object(refresh, "ESSENTIAL", {"/reviews/"}))
        refresh.git("init", "-q", "-b", "main")
        self.state.mkdir()
        (self.repo / "retired.html").write_text("keep")
        refresh.git("add", ".")
        refresh.git("commit", "-q", "-m", "Original")
        self.first = refresh.git("rev-parse", "HEAD")
        stack.enter_context(patch.object(refresh, "BASE_COMMIT", self.first))
        self.check = stack.enter_context(patch.object(refresh, "gate"))
        self.collect = stack.enter_context(patch.object(refresh, "collect"))
        refresh.git("init", "-q", "--bare", "-b", "main", str(self.remote))
        refresh.git("remote", "add", "origin", str(self.remote))
        refresh.git("push", "-q", "origin", "main")
        self.stage()

    def stage(self):
        fetch.write(self.state / "incoming/reviews/index.html", REVIEW)
        (self.state / "progress.jsonl").touch()
        self.collect.return_value = {"/reviews/": dict(type="text/html", sha256=fetch.digest(REVIEW))}

    def test_publication_history_backup_and_unchanged_run(self):
        refresh.refresh(self.state, self.backup, True)
        self.assertEqual(self.check.call_count, 2)
        self.assertEqual((self.repo / "reviews/index.html").read_bytes(), REVIEW)
        self.assertEqual((self.repo / "retired.html").read_text(), "keep")
        tip = refresh.head()
        self.assertEqual(refresh.git("rev-parse", "HEAD^"), self.first)
        self.assertEqual(refresh.remote(), tip)
        self.assertIn(tip, refresh.git("bundle", "list-heads", str(self.backup/"bactra.bundle")))
        self.stage()
        refresh.refresh(self.state, self.backup, True)
        self.assertEqual(refresh.head(), tip)

    def test_failed_guard_and_missing_indexes(self):
        self.check.side_effect = [None, RuntimeError("Actions")]
        with self.assertRaisesRegex(RuntimeError, "Actions"):
            refresh.refresh(self.state, self.backup, True)
        self.assertEqual(refresh.remote(), self.first)
        self.assertEqual(refresh.head(), self.first)
        with self.assertRaises(RuntimeError):
            refresh.proposed_tree(self.state, {}, self.first)

    def test_aborted_session_retains_recoverable_data(self):
        self.collect.side_effect = RuntimeError("interrupted")
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            refresh.refresh(self.state, self.backup, True)
        self.assertTrue((self.state / "incoming/reviews/index.html").exists())
        self.assertEqual(refresh.head(), self.first)

    def test_refuse_dirty_checkout(self):
        (self.repo / "local.md").write_text("do not touch")
        with self.assertRaisesRegex(RuntimeError, "clean"):
            refresh.refresh(self.state, self.backup, True)
        self.collect.assert_not_called()
