"""HTTP cache exercises. Run from the repository root with Python 3.10+."""

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from email.utils import formatdate, parsedate_to_datetime
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import re
from threading import Thread


POLICIES = {
    "/news": "public, max-age=60, s-maxage=3",
    "/review": "no-cache, max-age=60",
    "/receipt": "no-store",
    "/profile": "private, max-age=60",
    "/greeting": "public, max-age=60",
}


class Origin(HTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.now = 1735689600  # The origin and cache share a controllable clock.
        self.modified = self.now
        self.version = 1
        self.draft = b"draft"
        self.hits = Counter()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def date_time_string(self, timestamp=None):
        return formatdate(self.server.now if timestamp is None else timestamp, usegmt=True)

    def reply(self, status, body=b"", headers=None):
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if status not in (204, 304):
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        origin = self.server
        origin.hits[self.path] += 1
        if self.path == "/file":
            self.serve_file()
            return
        if self.path == "/draft":
            body = origin.draft
            tag = f'"v{origin.version}"'
            headers = {"Last-Modified": self.date_time_string(origin.modified)}
        elif self.path in POLICIES:
            body = b"edition 1"
            tag = '"edition-1"'
            headers = {"Cache-Control": POLICIES[self.path]}
            if self.path == "/greeting":
                french = self.headers.get("Accept-Language") == "fr"
                body = b"bonjour" if french else b"hello"
                tag = '"fr"' if french else '"en"'
                headers["Vary"] = "Accept-Language"
        else:
            self.reply(404)
            return
        headers["ETag"] = tag
        condition = self.headers.get("If-None-Match")
        if condition is not None:
            # The lab sends one tag. If-None-Match uses weak comparison.
            unchanged = condition == "*" or condition.removeprefix("W/") == tag
        elif self.path == "/draft" and "If-Modified-Since" in self.headers:
            try:
                date = parsedate_to_datetime(self.headers["If-Modified-Since"])
                unchanged = date.tzinfo is not None and origin.modified <= date.timestamp()
            except (ValueError, TypeError, OverflowError):
                unchanged = False
        else:
            unchanged = False
        if unchanged:
            self.reply(304, headers=headers)
        else:
            headers["Content-Type"] = "text/plain"
            self.reply(200, body, headers)

    def do_PUT(self):
        if self.path != "/draft":
            self.reply(404)
            return
        origin = self.server
        data = self.rfile.read(int(self.headers["Content-Length"]))
        condition = self.headers.get("If-Match")
        if condition not in (None, "*", f'"v{origin.version}"'):
            self.reply(412)
            return
        origin.draft = data
        origin.version += 1
        origin.modified = origin.now
        self.reply(204, headers={"ETag": f'"v{origin.version}"'})

    def serve_file(self):
        data = b"0123456789"
        tag = '"file-1"'
        headers = {"Accept-Ranges": "bytes", "ETag": tag}
        match = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        if match and self.headers.get("If-Range", tag) == tag:
            start = int(match[1])
            end = min(int(match[2]), len(data) - 1) if match[2] else len(data) - 1
            if start >= len(data):
                headers["Content-Range"] = f"bytes */{len(data)}"
                self.reply(416, headers=headers)
                return
            if start <= end:
                headers["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
                self.reply(206, data[start:end + 1], headers)
                return
        self.reply(200, data, headers)


@contextmanager
def serve():
    with Origin() as origin:
        worker = Thread(target=origin.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        try:
            yield origin
        finally:
            origin.shutdown()
            worker.join()


@dataclass
class Reply:
    status: int
    headers: dict
    body: bytes


def request(origin, path, headers=None, method="GET", body=None):
    conn = HTTPConnection(*origin.server_address, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return Reply(response.status, dict(response.getheaders()), response.read())
    finally:
        conn.close()


@dataclass
class Entry:
    reply: Reply
    vary: dict
    stored_at: int


def directives(reply):
    pairs = [item.strip().partition("=") for item in reply.headers["Cache-Control"].split(",")]
    return {name: value for name, _, value in pairs}


class Cache:
    """Model of GET caching for the five fixed POLICIES resources."""

    def __init__(self, origin, shared=True):
        self.origin = origin
        self.shared = shared
        self.entries = {}

    def get(self, path, headers=None):
        headers = dict(headers or {})
        entries = self.entries.setdefault(path, [])
        entry = next((item for item in entries
                      if all(headers.get(k) == v for k, v in item.vary.items())), None)
        if entry:
            policy = directives(entry.reply)
            age = self.origin.now - entry.stored_at
            age_directive = "s-maxage" if self.shared and "s-maxage" in policy else "max-age"
            lifetime = int(policy.get(age_directive, 0))
            if "no-cache" not in policy and age < lifetime:
                stored = entry.reply
                return "HIT", Reply(200, {**stored.headers, "Age": str(age)}, stored.body)
            headers["If-None-Match"] = entry.reply.headers["ETag"]

        response = request(self.origin, path, headers)
        if entry and response.status == 304:
            entry.reply.headers.update(response.headers)
            entry.stored_at = self.origin.now
            return "REVALIDATED(304)", entry.reply
        if entry:
            entries.remove(entry)
        policy = directives(response)
        if "no-store" in policy or (self.shared and "private" in policy):
            return "BYPASS", response
        vary = {key.strip(): headers.get(key.strip())
                for key in response.headers.get("Vary", "").split(",") if key.strip()}
        entries.append(Entry(response, vary, self.origin.now))
        return "MISS", response


def freshness(origin):
    cache = Cache(origin)
    for tick, expected, count in [(0, "MISS", 1), (2, "HIT", 1), (1, "REVALIDATED(304)", 2)]:
        origin.now += tick
        event, reply = cache.get("/news")
        assert (event, reply.status, reply.body, origin.hits["/news"]) == (expected, 200, b"edition 1", count)
        print(f"{event}  downstream={reply.status}  origin_calls={count}  Age={reply.headers.get('Age', '-')}")
        if event == "HIT":
            assert reply.headers["Age"] == "2"


def policies(origin):
    for shared in (True, False):
        cache = Cache(origin, shared=shared)
        kind = "shared" if shared else "private"
        for path, expected in [("/review", ["MISS", "REVALIDATED(304)"]),
                               ("/receipt", ["BYPASS", "BYPASS"]),
                               ("/profile", ["BYPASS", "BYPASS"] if shared else ["MISS", "HIT"])]:
            before = origin.hits[path]
            events = [cache.get(path)[0], cache.get(path)[0]]
            assert events == expected and origin.hits[path] - before == (1 if "HIT" in events else 2)
            stored = len(cache.entries[path])
            assert stored == (0 if "BYPASS" in events else 1)
            print(f"{kind:7}  {POLICIES[path]:23}  {' -> '.join(events)}  stored={stored}")


def vary(origin):
    cache = Cache(origin)
    for language, expected, body in [("en", "MISS", b"hello"), ("fr", "MISS", b"bonjour"),
                                     ("en", "HIT", b"hello")]:
        event, reply = cache.get("/greeting", {"Accept-Language": language})
        assert (event, reply.body, reply.headers["Vary"]) == (expected, body, "Accept-Language")
        print(f"{language}  {event}  {reply.body.decode()}  origin_calls={origin.hits['/greeting']}")
    assert origin.hits["/greeting"] == 2


def validators(origin):
    initial = request(origin, "/draft")
    tag = initial.headers["ETag"]
    modified = initial.headers["Last-Modified"]
    checks = [
        ({"If-None-Match": f"W/{tag}"}, 304),
        ({"If-Modified-Since": modified}, 304),
        ({"If-None-Match": '"other"', "If-Modified-Since": modified}, 200),
    ]
    for headers, expected in checks:
        reply = request(origin, "/draft", headers)
        assert (reply.status, reply.body) == (expected, b"" if expected == 304 else initial.body)
        print(f"{headers} -> {reply.status}  body_bytes={len(reply.body)}")


def updates(origin):
    alice = request(origin, "/draft").headers["ETag"]
    bob = request(origin, "/draft").headers["ETag"]
    assert alice == bob == '"v1"'
    for tag, data, expected in [(alice, b"alice", 204), (bob, b"bob", 412), ('W/"v2"', b"bob", 412)]:
        reply = request(origin, "/draft", {"If-Match": tag}, "PUT", data)
        assert reply.status == expected
        print(f'PUT {data.decode()}  If-Match={tag} -> {reply.status}')
    final = request(origin, "/draft")
    assert (final.body, final.headers["ETag"]) == (b"alice", '"v2"')
    print(f'GET -> {final.body.decode()}  ETag={final.headers["ETag"]}')


def ranges(origin):
    full = request(origin, "/file")
    tag = full.headers["ETag"]
    for span, validator, status, content_range, data in [
        ("bytes=3-5", tag, 206, "bytes 3-5/10", b"345"),
        ("bytes=10-", tag, 416, "bytes */10", b""),
        ("bytes=3-5", '"file-0"', 200, None, full.body),
    ]:
        reply = request(origin, "/file", {"Range": span, "If-Range": validator})
        assert (reply.status, reply.headers.get("Content-Range"), reply.body) == (status, content_range, data)
        print(f'{span}  If-Range={validator} -> {status}  Content-Range={content_range or "-"}  body={data!r}')


CASES = {case.__name__: case for case in (freshness, policies, vary, validators, updates, ranges)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", nargs="?", choices=CASES)
    parser.add_argument("--list", action="store_true", help="list available cases")
    args = parser.parse_args()
    if args.list:
        print("\n".join(CASES))
        return
    for name in [args.case] if args.case else CASES:
        print(f"[{name}]")
        with serve() as origin:
            CASES[name](origin)


if __name__ == "__main__":
    main()
