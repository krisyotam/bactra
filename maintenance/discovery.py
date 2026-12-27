"""Find canonical, first-party pages and static assets in Bactra's own HTML."""

from datetime import date
from html.parser import HTMLParser
from pathlib import PurePosixPath
import re
from urllib.parse import urljoin, urlsplit

from fetch import HOST

BASE = f"https://{HOST}"
SECTIONS = {"weblog", "notebooks", "reviews", "teaching", "research", "sloth",
            "Poetry", "bulletin", "CSSR", "thesis", "prob-notes", "election",
            "comp-mech-lectures"}
BLOCKED = {"admin", "includes", "config", "logs", "backup", "wp-admin", "wp-includes",
           "maintenance", "mathjax"}
EXTENSIONS = {".html", ".htm", ".css", ".pdf", ".png", ".gif", ".jpeg", ".jpg", ".webp"}
POST = re.compile(r'/weblog/[\w.+-]+\.html$')
YEAR = re.compile(r'/weblog/([0-9]{4})/$')
PERMALINK = re.compile(
    rb'<a\s[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>\s*permanent link\s*</a>', re.I)
NOTE_PERMALINK = re.compile(
    rb'<a\s[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>\s*permanent link\s+for\s+this\s+note\s*</a>',
    re.I)
NOTE = re.compile(rb'<dt>\s*<a\s+href=["\']([^"\']+\.html)["\']', re.I)


def seeds():
    yield from ("/", "/weblog/", "/notebooks/", "/weblog/index.rss",
                "/notebooks/index.rss", "/reviews/", "/research/", "/teaching/")
    for year in range(2003, date.today().year + 1):
        yield f"/weblog/{year}/"


def location(url):
    return url[1:] + ("index.html" if url.endswith("/") else "")


def canonical(page, href):
    """Resolve relative links to one HTTPS path. No queries or external hosts."""
    if not href or href.startswith("#") or "\\" in href:
        return None
    try:
        link = urlsplit(urljoin(BASE + page, href.strip()))
    except ValueError:
        return None
    if (link.scheme not in ("http", "https") or link.netloc.lower() not in (HOST, "www." + HOST)
            or link.query):
        return None
    path = link.path or "/"
    if not path.startswith("/") or len(path) > 320:
        return None
    if path.endswith("/index.html"):
        path = path[:-10]
    if path == "/":
        return path
    parts = path.strip("/").split("/")
    if (len(parts) > 7 or parts[0].lower() in BLOCKED or "//" in path or
            not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_+.~-]{0,160}", part)
                    for part in parts)):
        return None
    if len(parts) == 1 and parts[0] in SECTIONS:
        return "/" + parts[0] + "/"
    if path in ("/notebooks/index.rss", "/weblog/index.rss"):
        return path
    # Year pages contain the full posts. Avoid crawling duplicate day and
    # month calendars. The collector explicitly tries months for absent years.
    if re.match(r"^/(weblog|notebooks)/[0-9]{4}/[0-9]{2}/", path):
        return None
    if parts[0] in ("notebooks", "weblog") and len(parts) > 2:
        return None
    if not path.endswith("/"):
        if PurePosixPath(path).suffix.lower() not in EXTENSIONS:
            return None
    elif parts[0] in ("notebooks", "weblog") and not YEAR.fullmatch(path):
        return None
    return path


def permalinks(page, data):
    return {url for raw in PERMALINK.findall(data)
            if (url := canonical(page, raw.decode("latin-1"))) and POST.fullmatch(url)}


def notebooks(data):
    return {url for raw in NOTE.findall(data)
            if (url := canonical("/notebooks/", raw.decode("latin-1")))
            and url.startswith("/notebooks/")}


class Links(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.urls = set()

    def handle_starttag(self, tag, attrs):
        attr = {"a": "href", "link": "href", "img": "src", "area": "href"}.get(tag)
        if attr:
            url = canonical(self.page, dict(attrs).get(attr))
            if url:
                self.urls.add(url)


def links(page, body):
    parser = Links(page)
    # The old site mixes Latin-1 and UTF-8. URLs are ASCII. Never re-encode
    # the stored source when parsing the navigation.
    parser.feed(body.decode("latin-1"))
    parser.close()
    return parser.urls


def valid(url, mime, data):
    """Reject truncated, empty and common soft-error pages."""
    kind = (mime or "").split(";")[0].lower()
    if not data:
        return False
    ext = PurePosixPath(location(url)).suffix.lower()
    if ext in (".html", ".htm"):
        if kind not in ("text/html", "application/xhtml+xml") or b"\0" in data:
            return False
        lower = data.lower()
        title = re.search(br"<title[^>]*>(.*?)</title>", lower, re.S)
        # Early Bulletin articles start with a heading, subtitle and byline.
        if not title and url.startswith("/bulletin/"):
            return bool(re.match(
                rb"\s*<h1>.+?</h1>\s*<h2>.+?</h2>\s*<h4>by .+?shalizi(?:</a>)?</h4>\s*<p>\S",
                lower, re.S))
        if not title or not title[1].strip() or re.search(
                br"404 not found|object not found|page not found|site not found|"
                br"just a moment|forbidden|bad gateway|wayback machine|access denied",
                title[1]):
            return False
        if url == "/":
            return b"notebooks/" in lower and b"weblog/" in lower
        if url == "/notebooks/":
            return len(notebooks(data)) >= 500
        if url.startswith("/weblog/"):
            if b"three-toed sloth" not in lower or b"</html>" not in lower:
                return False
            posts = permalinks(url, data)
            # A server can return a real page at the wrong address with HTTP 200.
            return posts == {url} if POST.fullmatch(url) else bool(posts)
        if url.startswith("/notebooks/"):
            return (b"notebooks" in lower and b"</html>" in lower
                    and any(canonical(url, raw.decode("latin-1")) == url
                            for raw in NOTE_PERMALINK.findall(data)))
        return True
    if ext == ".rss":
        return b"<rss" in data[:4096] and b"</rss>" in data and b"<item" in data
    if ext == ".css":
        return kind == "text/css" and b"{" in data
    magic = {".pdf": b"%PDF-", ".gif": b"GIF8", ".jpg": b"\xff\xd8",
             ".jpeg": b"\xff\xd8", ".png": b"\x89PNG\r\n\x1a\n", ".webp": b"RIFF"}
    return ext in magic and data.startswith(magic[ext])
