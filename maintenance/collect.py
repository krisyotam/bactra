"""Resumable, read-only collection. All downloads stay outside the checkout."""

import heapq
import json
from pathlib import Path
import re

from discovery import YEAR, canonical, links, location, notebooks, permalinks, seeds, valid
from fetch import Client, digest, write

ESSENTIAL = {"/", "/weblog/", "/notebooks/", "/reviews/", "/weblog/index.rss", "/notebooks/index.rss"}
MONTH = re.compile(r"/weblog/\d{4}/(?:0[1-9]|1[0-2])/")


def priority(url):
    if url in ESSENTIAL or YEAR.fullmatch(url) or MONTH.fullmatch(url):
        return 0
    if url.startswith("/notebooks/"):
        return 1
    if url.startswith("/weblog/"):
        return 2
    if url.startswith("/reviews/"):
        return 3
    return 4


def read_json(path):
    return json.loads(path.read_bytes()) if path.exists() else {}


def page_path(root, url):
    path = root / location(url)
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Path outside archive: {url}")
    return path


def cached_headers(path, record):
    if not record or not path.is_file() or record.get("sha256") != digest(path.read_bytes()):
        return {}
    if record.get("etag"):
        return {"If-None-Match": record["etag"]}
    if record.get("modified"):
        return {"If-Modified-Since": record["modified"]}
    return {}


def saved_body(root, state, url, record):
    if "sha256" not in record:
        return None
    path = page_path(state / "incoming", url)
    if not path.exists():
        path = page_path(root, url)
    body = path.read_bytes()
    if digest(body) != record["sha256"] or not valid(url, record["type"], body):
        raise RuntimeError(f"Invalid cached page: {url}")
    return body


def request(client, root, state, url, previous):
    local = page_path(root, url)
    headers = cached_headers(local, previous)
    code, info, body = client.get(url, headers)
    if code == 304:
        if not headers:
            raise RuntimeError(f"Unexpected 304 for {url}")
        return {**previous, "status": 304}
    record = {"status": code}
    if code in (301, 302, 303, 307, 308):
        record["target"] = canonical(url, info.get("location"))
        return record
    if code in (403, 404, 410):
        return record
    if code != 200:
        raise RuntimeError(f"{url} returned HTTP {code}")
    mime = info.get("content-type", "")
    if not valid(url, mime, body):
        record["invalid"] = True
        return record
    record.update(type=mime, size=len(body), sha256=digest(body),
                  etag=info.get("etag"), modified=info.get("last-modified"))
    if not local.is_file() or local.read_bytes() != body:
        write(page_path(state / "incoming", url), body)
    return record


def replay(state):
    path = state / "progress.jsonl"
    records = {}
    if path.exists():
        with path.open("rb+") as file:
            while True:
                pos = file.tell()
                line = file.readline()
                if not line.endswith(b"\n"):
                    file.truncate(pos)
                    break
                url, record = json.loads(line)
                records[url] = record
    return records


def children(root, state, url, record):
    if record.get("target"):
        yield record["target"]
    if "sha256" not in record:
        # Retain the existing page, then try the published month archives
        # when a year index is missing (notably 2004).
        if YEAR.fullmatch(url):
            for month in range(1, 13):
                yield f"{url}{month:02}/"
        return
    if not location(url).lower().endswith((".html", ".htm")):
        return
    data = saved_body(root, state, url, record)
    yield from links(url, data)
    if url.startswith("/weblog/"):
        yield from permalinks(url, data)
    if url == "/notebooks/":
        yield from notebooks(data)


def collect(root, state, tracked):
    """Recheck existing files plus links reachable from the current indexes."""
    state.mkdir(exist_ok=True, parents=True)
    previous = read_json(state / "validators.json")
    records = replay(state)
    queue = []
    seen = set()

    def add(url):
        if url and url not in seen:
            if not MONTH.fullmatch(url) and canonical("/", url) != url:
                raise ValueError(f"Non-canonical URL: {url}")
            seen.add(url)
            heapq.heappush(queue, (priority(url), url))

    for url in seeds():
        add(url)
    for path in tracked:
        if not path.startswith("maintenance/"):
            add(canonical("/", "/" + path))
    for url in records:
        add(url)

    client = Client(state)
    try:
        with (state / "progress.jsonl").open("ab", buffering=0) as journal:
            while queue:
                _, url = heapq.heappop(queue)
                if url not in records:
                    record = request(client, root, state, url, previous.get(url))
                    if url in ESSENTIAL and "sha256" not in record:
                        raise RuntimeError(f"Missing required index: {url}")
                    journal.write(json.dumps([url, record]).encode() + b"\n")
                    records[url] = record
                    if len(records) % 25 == 0 or "sha256" not in record:
                        print(f"{len(records)}/{len(seen)} {record['status']} {url}", flush=True)
                for link in children(root, state, url, records[url]):
                    add(link)
    finally:
        client.close()
    print(f"Checked {len(records)} URLs, {sum('sha256' in r for r in records.values())} valid", flush=True)
    return records
