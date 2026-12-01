"""HTTP/1.1 experiments. Run with Python 3.10+; only loopback is used."""

import argparse
import gzip
import json
import socket
import threading
from contextlib import closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener


TEXT = ("杯" * 4 + "!").encode("utf-8")
REPORT = b"status=ready\n" * 512


class LabServer(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.record = None
        self.orders = {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def end_headers(self):
        if self.close_connection:
            self.send_header("Connection", "close")
        super().end_headers()

    def reply(self, status, body=b"", headers=None):
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/inspect":
            report = {"line": self.requestline, "host": self.headers["Host"]}
            self.reply(200, json.dumps(report).encode(), {"Content-Type": "application/json"})
        elif path == "/record":
            if self.server.record is None:
                self.reply(404)
            else:
                self.reply(200, self.server.record, {"Content-Type": "text/plain"})
        elif path == "/orders":
            self.reply(405, headers={"Allow": "POST"})
        elif path in self.server.orders:
            self.reply(200, self.server.orders[path], {"Content-Type": "text/plain"})
        elif path == "/maintenance":
            self.reply(503, headers={"Retry-After": "1"})
        elif path == "/receipt":
            self.reply(200, b"GET receipt")
        elif path == "/menu":
            self.menu()
        elif path == "/report":
            headers = {"Content-Type": "text/plain", "Vary": "Accept-Encoding"}
            body = REPORT
            if self.headers.get("Accept-Encoding", "").lower() == "gzip":
                body = gzip.compress(body, mtime=0)
                headers["Content-Encoding"] = "gzip"
            self.reply(200, body, headers)
        elif path == "/fixed":
            self.reply(200, TEXT, {"Content-Type": "text/plain; charset=utf-8"})
        elif path == "/chunks":
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            for chunk in (TEXT[:-1], TEXT[-1:]):
                self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
        elif path == "/peer":
            self.reply(200, str(self.client_address[1]).encode())
        else:
            self.reply(404)

    def menu(self):
        # Only the individual media types used in the exercise are handled.
        media_type = self.headers.get("Accept", "*/*")
        if media_type == "*/*":
            media_type = "application/json"
        variants = {"application/json": b'{"drink":"coffee"}', "text/plain": b"coffee"}
        if media_type in variants:
            self.reply(200, variants[media_type], {"Content-Type": media_type, "Vary": "Accept"})
        else:
            self.reply(406, headers={"Vary": "Accept"})

    def do_HEAD(self):
        if self.path == "/fixed":
            self.reply(200, TEXT, {"Content-Type": "text/plain; charset=utf-8"})
        else:
            self.reply(404)

    def read_body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))

    def do_PUT(self):
        body = self.read_body()
        if self.path != "/record":
            self.reply(404)
        elif self.headers.get_content_type() != "text/plain":
            self.reply(415)
        else:
            status = 201 if self.server.record is None else 204
            self.server.record = body
            self.reply(status)

    def do_DELETE(self):
        if self.path == "/record" and self.server.record is not None:
            self.server.record = None
            self.reply(204)
        else:
            self.reply(404)

    def do_POST(self):
        body = self.read_body()
        if self.path == "/orders":
            location = f"/orders/{len(self.server.orders) + 1}"
            self.server.orders[location] = body
            self.reply(201, headers={"Location": location})
        elif self.path == "/see-other":
            self.reply(303, headers={"Location": "/receipt"})
        elif self.path == "/temporary":
            self.reply(307, headers={"Location": "/receipt"})
        elif self.path == "/receipt":
            self.reply(200, b"POST " + body)
        else:
            self.reply(404)


def request(conn, method, target, body=None, headers=None):
    conn.request(method, target, body=body, headers=headers or {})
    with conn.getresponse() as response:
        return response.status, response.headers, response.read()


def target(conn):
    origin = f"http://{conn.host}:{conn.port}"
    url = origin + "/inspect?page=2#row-4"
    with build_opener(ProxyHandler({})).open(url, timeout=5) as response:
        report = json.load(response)
        status = response.status
        reason = response.reason
        version = response.version
    assert report["line"] == "GET /inspect?page=2 HTTP/1.1"
    assert report["host"] == f"{conn.host}:{conn.port}"
    assert status == 200 and version == 11
    print(f"URL {url}\n{report['line']}\nHost: {report['host']}\nHTTP/1.1 {status} {reason}")


def methods(conn):
    content_type = {"Content-Type": "text/plain"}
    writes = [request(conn, "PUT", "/record", b"blue", content_type)[0] for _ in range(2)]
    reads = [request(conn, "GET", "/record")[2] for _ in range(2)]
    deletes = [request(conn, "DELETE", "/record")[0] for _ in range(2)]
    assert writes == [201, 204] and reads == [b"blue", b"blue"]
    assert deletes == [204, 404] and request(conn, "GET", "/record")[0] == 404
    locations = []
    for _ in range(2):
        status, fields, _ = request(conn, "POST", "/orders", b"one coffee")
        assert status == 201
        locations.append(fields["Location"])
        assert request(conn, "GET", fields["Location"])[2] == b"one coffee"
    assert locations == ["/orders/1", "/orders/2"]
    print(f"PUT {writes}, GET {reads}, DELETE {deletes}, POST Location {locations}")


def status(conn):
    # Split the normal Expect handshake so both the interim and final status are visible.
    with socket.create_connection((conn.host, conn.port), timeout=5) as sock:
        head = (f"POST /orders HTTP/1.1\r\nHost: {conn.host}:{conn.port}\r\n"
                "Expect: 100-continue\r\nContent-Length: 1\r\n\r\n")
        sock.sendall(head.encode("ascii"))
        with sock.makefile("rb") as stream:
            interim = stream.readline().split()[1]
            end_of_headers = stream.readline()
            assert interim == b"100" and end_of_headers == b"\r\n"
            sock.sendall(b"x")
            final = stream.readline().split()[1]
            assert final == b"201"
            while stream.readline() not in (b"\r\n", b""):
                pass
        print(f"Expect: 100-continue -> {interim.decode()} -> send body -> {final.decode()}")
    missing = request(conn, "GET", "/unknown")[0]
    method, fields, _ = request(conn, "GET", "/orders")
    media = request(conn, "PUT", "/record", b"{}", {"Content-Type": "application/json"})[0]
    assert (missing, method, fields["Allow"], media) == (404, 405, "POST", 415)
    print(f"GET /unknown -> {missing}; GET /orders -> {method} Allow: {fields['Allow']}")
    print(f"PUT /record Content-Type: application/json -> {media}")
    unavailable, fields, _ = request(conn, "GET", "/maintenance")
    assert unavailable == 503 and fields["Retry-After"] == "1"
    print(f"GET /maintenance -> {unavailable}, Retry-After: {fields['Retry-After']}")


def redirects(conn):
    for path in ("/see-other", "/temporary"):
        body = b"order=7"
        code, fields, _ = request(conn, "POST", path, body)
        assert code == (303 if path == "/see-other" else 307)
        assert fields["Location"] == "/receipt"
        # http.client does not redirect automatically. Apply the status semantics.
        if code == 303:
            method = "GET"
            body = None
        else:
            method = "POST"
        status, _, reply = request(conn, method, fields["Location"], body)
        assert status == 200 and reply == (b"GET receipt" if code == 303 else b"POST order=7")
        print(f"POST {path} -> {code} -> {method} /receipt -> {reply.decode()}")


def negotiation(conn):
    cases = (("application/json", 200, b'{"drink":"coffee"}'),
             ("text/plain", 200, b"coffee"), ("image/png", 406, b""))
    for accept, expected, content in cases:
        status, fields, body = request(conn, "GET", "/menu", headers={"Accept": accept})
        assert status == expected and body == content and fields["Vary"] == "Accept"
        if status == 200:
            assert fields["Content-Type"] == accept
        print(f"Accept: {accept} -> {status}, Vary: {fields['Vary']}, body={body!r}")


def framing(conn):
    status, fields, body = request(conn, "GET", "/fixed")
    assert status == 200 and fields["Content-Length"] == "13" and body == TEXT
    status, head, body = request(conn, "HEAD", "/fixed")
    assert status == 200 and head["Content-Length"] == "13" and body == b""
    status, fields, decoded = request(conn, "GET", "/chunks")
    assert status == 200 and fields["Transfer-Encoding"] == "chunked"
    assert "Content-Length" not in fields and decoded == TEXT

    # Ask for closure only to capture the entire raw exchange with a simple read.
    with socket.create_connection((conn.host, conn.port), timeout=5) as sock:
        query = f"GET /chunks HTTP/1.1\r\nHost: {conn.host}:{conn.port}\r\nConnection: close\r\n\r\n"
        sock.sendall(query.encode("ascii"))
        with sock.makefile("rb") as stream:
            _, wire_body = stream.read().split(b"\r\n\r\n", 1)
    assert wire_body == b"c\r\n" + TEXT[:-1] + b"\r\n1\r\n!\r\n0\r\n\r\n"
    print(f"GET /fixed: {len(TEXT.decode())} characters, {len(TEXT)} octets; HEAD: 0 octets")
    print(f"GET /chunks: raw={wire_body!r}; decoded={len(decoded)} octets")


def reuse(conn):
    first = request(conn, "GET", "/peer")[2]
    first_socket = conn.sock
    second = request(conn, "GET", "/peer")[2]
    assert first_socket is not None and first_socket is conn.sock and first == second
    request(conn, "GET", "/peer", headers={"Connection": "close"})
    assert conn.sock is None
    third = request(conn, "GET", "/peer")[2]
    assert conn.sock is not None and conn.sock is not first_socket
    print(f"two GETs, same connection: peer ports {int(first)}, {int(second)}")
    print(f"Connection: close; next GET established a new socket with peer port {int(third)}")


def encoding(conn):
    for accept in ("identity", "gzip"):
        status, fields, body = request(conn, "GET", "/report", headers={"Accept-Encoding": accept})
        assert status == 200 and fields["Vary"] == "Accept-Encoding"
        assert len(body) == int(fields["Content-Length"]) and "Transfer-Encoding" not in fields
        if accept == "gzip":
            assert fields["Content-Encoding"] == "gzip" and len(body) < len(REPORT)
            decoded = gzip.decompress(body)
        else:
            assert "Content-Encoding" not in fields
            decoded = body
        assert decoded == REPORT
        print(f"Accept-Encoding: {accept}, Content-Encoding: {fields.get('Content-Encoding', '(absent)')}, "
              f"Content-Length: {len(body)}, decoded: {len(decoded)}, Vary: {fields['Vary']}")


CASES = {case.__name__: case for case in
         (target, methods, status, redirects, negotiation, framing, reuse, encoding)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", nargs="?", choices=CASES)
    parser.add_argument("--list", action="store_true", help="list the experiments")
    args = parser.parse_args()
    if args.list:
        print("\n".join(CASES))
        return
    for name in ([args.case] if args.case else CASES):
        with LabServer() as server:
            worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
            worker.start()
            try:
                with closing(HTTPConnection(*server.server_address, timeout=5)) as conn:
                    CASES[name](conn)
                print(f"PASS {name}")
            finally:
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    main()
