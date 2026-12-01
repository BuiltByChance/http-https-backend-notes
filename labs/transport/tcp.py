"""TLS and HTTP/1.1 or HTTP/2 clients talking to a local TLS server."""

import asyncio
from contextlib import asynccontextmanager
import ssl

from h2.config import H2Configuration
from h2.connection import H2Connection
from h2.events import DataReceived, RequestReceived, ResponseReceived, StreamEnded


def client_tls(root, protocols):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
    if root:
        ctx.load_verify_locations(cafile=str(root))
    ctx.set_alpn_protocols(protocols)
    return ctx


async def serve_h2(reader, writer):
    h2 = H2Connection(config=H2Configuration(client_side=False))
    h2.initiate_connection()
    writer.write(h2.data_to_send())
    paths = {}
    while data := await reader.read(65535):
        for evt in h2.receive_data(data):
            if isinstance(evt, RequestReceived):
                paths[evt.stream_id] = dict(evt.headers)[b":path"]
            elif isinstance(evt, DataReceived):
                h2.acknowledge_received_data(evt.flow_controlled_length, evt.stream_id)
            elif isinstance(evt, StreamEnded):
                h2.send_headers(evt.stream_id, [(b":status", b"200")])
                h2.send_data(evt.stream_id, paths.pop(evt.stream_id), end_stream=True)
        writer.write(h2.data_to_send())
        await writer.drain()


@asynccontextmanager
async def tls_server(pki, leaf_only=False, *, handshake_only=False):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(pki.leaf if leaf_only else pki.chain, pki.key)
    ctx.set_alpn_protocols(["h2", "http/1.1"])
    names = []
    ctx.sni_callback = lambda _socket, name, _context: names.append(name)

    async def handle(reader, writer):
        try:
            ssl_socket = writer.get_extra_info("ssl_object")
            if handshake_only:
                await reader.read(1)
            elif ssl_socket.selected_alpn_protocol() == "h2":
                await serve_h2(reader, writer)
            else:
                while True:
                    request = await reader.readuntil(b"\r\n\r\n")
                    path = request.split(b" ", 2)[1]
                    length = str(len(path)).encode()
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: " + length
                                 + b"\r\n\r\n" + path)
                    await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=ctx)
    async with server:
        yield server.sockets[0].getsockname()[1], names


@asynccontextmanager
async def open_tls(port, root, protocols, *, hostname="localhost", trace=None):
    ctx = client_tls(root, protocols)
    if trace is not None and hasattr(ctx, "_msg_callback"):
        # CPython's optional OpenSSL diagnostic hook. Collect message names, never keys.
        def record(_socket, direction, _version, content_type, msg_type, _data):
            if content_type.name == "HANDSHAKE" and msg_type.name != "NEWSESSION_TICKET":
                trace.append((direction, msg_type.name))

        ctx._msg_callback = record
    reader, writer = await asyncio.open_connection(
        "127.0.0.1", port, ssl=ctx, server_hostname=hostname
    )
    try:
        yield reader, writer
    finally:
        writer.close()
        await writer.wait_closed()


def h1_request(port, path):
    return f"GET {path} HTTP/1.1\r\nHost: localhost:{port}\r\n\r\n".encode()


async def h1_response(reader):
    header = await reader.readuntil(b"\r\n\r\n")
    status, length = header.split(b"\r\n")[:2]
    assert status == b"HTTP/1.1 200 OK"
    field, value = length.split(b":", 1)
    assert field.lower() == b"content-length"
    return await reader.readexactly(int(value))


async def handshake(pki):
    trace = []
    async with tls_server(pki) as (port, names):
        async with open_tls(port, pki.root, ["http/1.1"], trace=trace) as (reader, writer):
            tls = writer.get_extra_info("ssl_object")
            assert tls.version() == "TLSv1.3" and names == ["localhost"]
            assert ("DNS", "localhost") in tls.getpeercert()["subjectAltName"]
            if trace:
                assert ("read", "CERTIFICATE_VERIFY") in trace
                assert ("read", "FINISHED") in trace and ("write", "FINISHED") in trace
                print("TLS messages: " + " -> ".join(f"{d}:{m}" for d, m in trace))
            writer.write(h1_request(port, "/ready"))
            assert await h1_response(reader) == b"/ready"
            print(f"SNI={names[0]} TLS={tls.version()} cipher={tls.cipher()[0]} "
                  f"ALPN={tls.selected_alpn_protocol()} HTTP=200 body=/ready")


async def trust(pki):
    async with tls_server(pki) as (full_port, _), tls_server(pki, leaf_only=True) as (leaf_port, _):
        trials = [
            ("unknown-root", full_port, None, "localhost"),
            ("missing-intermediate", leaf_port, pki.root, "localhost"),
            ("name-mismatch", full_port, pki.root, "other.test"),
        ]
        for label, port, root, name in trials:
            try:
                async with open_tls(port, root, ["http/1.1"], hostname=name):
                    raise AssertionError(f"{label} unexpectedly verified")
            except ssl.SSLCertVerificationError as exc:
                print(f"{label}: rejected ({exc.verify_message})")
        async with open_tls(full_port, pki.root, ["http/1.1"]) as (reader, writer):
            writer.write(h1_request(full_port, "/ready"))
            assert await h1_response(reader) == b"/ready"
            print("trusted-root + full-chain + matching-name: HTTP=200")


async def alpn(pki):
    async with tls_server(pki, handshake_only=True) as (port, _):
        for offered, expected in [(["http/1.1", "h2"], "h2"), (["http/1.1"], "http/1.1")]:
            async with open_tls(port, pki.root, offered) as (_, writer):
                tls = writer.get_extra_info("ssl_object")
                assert tls.selected_alpn_protocol() == expected
                print(f"offered={offered} TLS={tls.version()} selected={expected}")


async def h1(pki):
    async with tls_server(pki) as (port, _):
        async with open_tls(port, pki.root, ["http/1.1"]) as (reader, writer):
            writer.write(h1_request(port, "/first") + h1_request(port, "/second"))
            bodies = [await h1_response(reader), await h1_response(reader)]
            assert bodies == [b"/first", b"/second"]
            print("HTTP/1.1 one TCP connection, pipelined GETs: /first -> /second")


async def h2_streams(pki):
    async with tls_server(pki) as (port, _):
        async with open_tls(port, pki.root, ["h2"]) as (reader, writer):
            assert writer.get_extra_info("ssl_object").selected_alpn_protocol() == "h2"
            h2 = H2Connection(config=H2Configuration(client_side=True))
            h2.initiate_connection()
            for sid, method, path, done in [(1, "POST", "/slow", False), (3, "GET", "/fast", True)]:
                h2.send_headers(sid, [(":method", method), (":scheme", "https"),
                                      (":authority", f"localhost:{port}"), (":path", path)],
                                end_stream=done)
            writer.write(h2.data_to_send())
            bodies = {1: b"", 3: b""}
            finished = []
            while len(finished) < 2:
                data = await reader.read(65535)
                if not data:
                    raise EOFError("HTTP/2 connection closed before both responses")
                for evt in h2.receive_data(data):
                    if isinstance(evt, ResponseReceived):
                        assert dict(evt.headers)[b":status"] == b"200"
                    elif isinstance(evt, DataReceived):
                        bodies[evt.stream_id] += evt.data
                        h2.acknowledge_received_data(evt.flow_controlled_length, evt.stream_id)
                    elif isinstance(evt, StreamEnded):
                        finished.append(evt.stream_id)
                        if evt.stream_id == 3:
                            h2.send_data(1, b"done", end_stream=True)
                writer.write(h2.data_to_send())
                await writer.drain()
            assert finished == [3, 1] and bodies == {1: b"/slow", 3: b"/fast"}
            print("ALPN=h2 one TCP connection, status=200, finished=3:/fast -> 1:/slow")
