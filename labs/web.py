"""Browser and reverse-proxy exercises on ephemeral loopback ports."""

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection, RemoteDisconnected
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import threading
from urllib import request


@contextmanager
def serve(handler, tls_context=None, **settings):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        if tls_context:
            server.socket = tls_context.wrap_socket(server.socket, server_side=True)
        for key, value in settings.items():
            setattr(server, key, value)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def origin(server):
    return f"http://127.0.0.1:{server.server_port}"


def exchange(server, method, path, headers=None, body=None):
    conn = HTTPConnection(*server.server_address, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.headers, response.read()
    finally:
        conn.close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", headers=None):
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)


class Page(Handler):
    def do_GET(self):
        if self.path == "/lab/session/page":
            html = Path(__file__).with_name("browser.html").read_text(encoding="utf-8")
            html = html.replace("__API_ORIGIN__", self.server.api_origin)
            self.reply(200, html.encode(), {"Content-Type": "text/html; charset=utf-8"})
        elif self.path in ("/lab/session/me", "/other/me"):
            cookies = [item.strip() for item in self.headers.get("Cookie", "").split(";")]
            signed_in = f"http_notes_sid={self.server.sid}" in cookies
            self.reply(200, b"member" if signed_in else b"guest", {"Cache-Control": "no-store"})
        else:
            self.reply(404)

    def do_POST(self):
        if self.path == "/lab/session/start":
            cookie = f"http_notes_sid={self.server.sid}; Path=/lab/session; HttpOnly; SameSite=Lax"
            self.reply(204, headers={"Set-Cookie": cookie, "Cache-Control": "no-store"})
        else:
            self.reply(404)


class Api(Handler):
    def cors_headers(self):
        headers = {"Vary": "Origin"}
        if self.path == "/cors/allow" and self.headers.get("Origin") == self.server.page_origin:
            headers["Access-Control-Allow-Origin"] = self.server.page_origin
            headers["Access-Control-Allow-Credentials"] = "true"
        return headers

    def do_OPTIONS(self):
        headers = self.cors_headers()
        requested = self.headers.get("Access-Control-Request-Headers", "").lower()
        if ("Access-Control-Allow-Origin" in headers
                and self.headers.get("Access-Control-Request-Method") == "PUT"
                and requested == "x-lab-mode"):
            headers.update({"Access-Control-Allow-Methods": "PUT",
                            "Access-Control-Allow-Headers": "X-Lab-Mode"})
            self.reply(204, headers=headers)
        else:
            self.reply(403, headers=headers)

    def do_PUT(self):
        if self.path == "/cors/allow" and self.headers.get("X-Lab-Mode") == "review":
            self.reply(200, b"accepted", self.cors_headers())
        else:
            self.reply(404)

    def do_GET(self):
        if self.path == "/cors/hidden":
            self.reply(200, b"received", self.cors_headers())
        else:
            self.reply(404)


@contextmanager
def web_pair():
    with serve(Page, api_origin="", sid=secrets.token_hex(12)) as page:
        with serve(Api, page_origin=origin(page)) as api:
            page.api_origin = origin(api)
            yield page, api


def cookies():
    with web_pair() as (page, _):
        base = origin(page)
        jar = CookieJar()
        client = request.build_opener(request.ProxyHandler({}), request.HTTPCookieProcessor(jar))

        def who(path):
            with client.open(base + path, timeout=5) as res:
                return res.read().decode()

        before = who("/lab/session/me")
        with client.open(request.Request(base + "/lab/session/start", method="POST"), timeout=5) as res:
            assert res.status == 204 and "HttpOnly" in res.headers["Set-Cookie"]
        within = who("/lab/session/me")
        outside = who("/other/me")
        assert (before, within, outside) == ("guest", "member", "guest")
        print(f"cookies | before={before}, matching path={within}, other path={outside}")


def cors():
    with web_pair() as (page, api):
        source = origin(page)
        preflight = {"Origin": source, "Access-Control-Request-Method": "PUT",
                     "Access-Control-Request-Headers": "x-lab-mode"}
        status, headers, _ = exchange(api, "OPTIONS", "/cors/allow", preflight)
        assert status == 204 and headers["Access-Control-Allow-Origin"] == source
        assert headers["Access-Control-Allow-Methods"] == "PUT" and headers["Vary"] == "Origin"
        assert headers["Access-Control-Allow-Headers"].lower() == "x-lab-mode"
        assert headers["Access-Control-Allow-Credentials"] == "true"
        status, headers, body = exchange(api, "PUT", "/cors/allow", {"Origin": source, "X-Lab-Mode": "review"})
        assert (status, body) == (200, b"accepted") and headers["Access-Control-Allow-Origin"] == source
        status, headers, _ = exchange(api, "OPTIONS", "/cors/deny", preflight)
        assert status == 403 and "Access-Control-Allow-Origin" not in headers
        status, headers, _ = exchange(api, "GET", "/cors/hidden", {"Origin": source})
        assert status == 200 and "Access-Control-Allow-Origin" not in headers
        print("cors | OPTIONS 204 -> PUT 200; denied OPTIONS 403; simple GET 200 without allow-origin")


class Upstream(Handler):
    def do_GET(self):
        if self.path == "/inspect":
            fields = {k: self.headers.get(k) for k in ("Host", "Via", "Forwarded", "Accept-Language", "X-Lab-Note")}
            self.reply(200, json.dumps(fields).encode(), {"Content-Type": "application/json"})
        elif self.path == "/slow":
            # The gateway releases this handler after its read deadline expires.
            self.server.release.wait(timeout=10)
            self.close_connection = True
        elif self.path == "/offline":
            self.close_connection = True
        else:
            self.reply(404)


class Gateway(Handler):
    def do_GET(self):
        connection_options = {s.strip().lower() for s in self.headers.get("Connection", "").split(",")}
        headers = {name: self.headers[name] for name in ("Accept-Language", "X-Lab-Note")
                   if name in self.headers and name.lower() not in connection_options}
        headers["Via"] = "1.1 lab-gateway"
        headers["Forwarded"] = f"for={self.client_address[0]};proto=http"
        upstream = HTTPConnection(*self.server.upstream.server_address, timeout=1)
        try:
            upstream.request("GET", self.path, headers=headers)
            res = upstream.getresponse()
            body = res.read()
            headers_out = {"Via": "1.1 lab-gateway"}
            if res.headers.get("Content-Type"):
                headers_out["Content-Type"] = res.headers["Content-Type"]
            self.reply(res.status, body, headers_out)
        except TimeoutError:
            self.server.upstream.release.set()
            self.reply(504)
        except (RemoteDisconnected, ConnectionError):
            self.reply(502)
        finally:
            upstream.close()


@contextmanager
def gateway_pair():
    with serve(Upstream, release=threading.Event()) as upstream:
        with serve(Gateway, upstream=upstream) as gateway:
            yield gateway, upstream


def proxy():
    with gateway_pair() as (gateway, upstream):
        headers = {"Accept-Language": "zh", "X-Lab-Note": "trace"}
        status, reply, data = exchange(gateway, "GET", "/inspect", headers)
        first = json.loads(data)
        assert status == 200 and first["X-Lab-Note"] == "trace" and reply["Via"] == "1.1 lab-gateway"
        headers["Connection"] = "X-Lab-Note"
        status, _, data = exchange(gateway, "GET", "/inspect", headers)
        second = json.loads(data)
        assert status == 200 and second["X-Lab-Note"] is None and second["Accept-Language"] == "zh"
        assert second["Host"] == f"127.0.0.1:{upstream.server_port}"
        assert second["Via"] == "1.1 lab-gateway" and second["Forwarded"] == "for=127.0.0.1;proto=http"
        print(f"proxy | ordinary field=trace, connection-nominated field=null; upstream saw {data.decode()}")


def gateway():
    with gateway_pair() as (front, _):
        codes = [exchange(front, "GET", path)[0] for path in ("/missing", "/offline", "/slow")]
        assert codes == [404, 502, 504]
        print("gateway | upstream response=404, upstream disconnected=502, upstream deadline=504")


CASES = {fn.__name__: fn for fn in (cookies, cors, proxy, gateway)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", nargs="?", choices=CASES)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--list", action="store_true")
    options.add_argument("--browser", action="store_true", help="serve the interactive two-origin experiment")
    args = parser.parse_args()
    if args.list:
        print(*CASES, sep="\n")
    elif args.browser:
        with web_pair() as (page, _):
            print(origin(page) + "/lab/session/page", flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass
    else:
        for case in [args.case] if args.case else CASES:
            CASES[case]()
