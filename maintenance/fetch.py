"""Polite, same-host retrieval of the public Bactra archive."""

import hashlib
import http.client
import os
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import time
from urllib.robotparser import RobotFileParser

HOST = "bactra.org"
AGENT = "BactraArchive/1.0 (+https://github.com/krisyotam/bactra.org)"
MIN_DELAY = 10.0
LIMIT = 32 * 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def retry_after(header, fallback):
    if header:
        try:
            delay = (int(header) if header.isdecimal() else
                     (parsedate_to_datetime(header) - datetime.now(timezone.utc)).total_seconds())
            return max(fallback, delay)
        except (ValueError, TypeError, OverflowError):
            pass
    return fallback


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    with tmp.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


class Client:
    def __init__(self, state):
        self.connection = http.client.HTTPSConnection(HOST, timeout=45)
        self.clock = state / "next-request"
        self.delay = MIN_DELAY
        self.robots = RobotFileParser()
        code, info, data = self._request("/robots.txt", {})
        if code != 200 or b"user-agent:" not in data.lower():
            raise RuntimeError("Cannot verify robots.txt, stopping")
        self.robots.parse(data.decode("utf-8").splitlines())
        self.delay = max(MIN_DELAY, self.robots.crawl_delay(AGENT) or 0)
        self.defer(self.delay)

    def close(self):
        self.connection.close()

    def defer(self, delay):
        write(self.clock, str(time.time() + delay).encode())

    def _request(self, path, headers):
        for attempt in range(3):
            if self.clock.exists():
                wait = float(self.clock.read_text()) - time.time()
                if wait > 3600:
                    raise RuntimeError("Server requested an extended pause")
                if wait > 0:
                    time.sleep(wait)
            self.defer(self.delay + 0.1)
            try:
                self.connection.request("GET", path, headers={"User-Agent": AGENT, "Connection": "close", **headers})
                response = self.connection.getresponse()
                size = response.length
                body = response.read(LIMIT + 1)
                if len(body) > LIMIT:
                    raise RuntimeError(f"{path}: exceeds {LIMIT} bytes")
                if size is not None and size != len(body):
                    raise http.client.IncompleteRead(body, size - len(body))
                info = {k.lower(): v for k, v in response.getheaders()}
                if response.status != 429 and response.status < 500:
                    return response.status, info, body
                delay = retry_after(info.get("retry-after"), 60 * (attempt + 1))
                self.defer(delay)
                if attempt == 2 or delay > 600:
                    raise RuntimeError(f"{path}: HTTP {response.status}. Paused for {delay}s")
            except (OSError, http.client.HTTPException):
                if attempt == 2:
                    raise
                self.defer(self.delay + attempt * 15)
            self.connection.close()

    def get(self, path, headers=None):
        if not path.startswith("/") or path.startswith("//") or not self.robots.can_fetch(AGENT, path):
            raise ValueError(f"Disallowed path: {path}")
        return self._request(path, headers or {})
