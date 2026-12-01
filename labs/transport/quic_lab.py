"""Two HTTP/3 requests over one IPv4 loopback UDP connection."""

import asyncio
import socket

from aioquic.asyncio.protocol import QuicConnectionProtocol
from aioquic.asyncio.server import QuicServer
from aioquic.h3.connection import H3Connection
from aioquic.h3.events import DataReceived, HeadersReceived
from aioquic.quic.configuration import QuicConfiguration
from aioquic.quic.connection import QuicConnection
from aioquic.quic.events import HandshakeCompleted
from aioquic.quic.packet import QuicStreamFrame
from aioquic.quic.stream import QuicStreamReceiver


def show_ordered_delivery():
    # Drive two real receive buffers directly so the missing byte is deterministic.
    slow = QuicStreamReceiver(stream_id=0, readable=True)
    fast = QuicStreamReceiver(stream_id=4, readable=True)
    assert slow.handle_frame(QuicStreamFrame(offset=1, data=b"B")) is None
    assert fast.handle_frame(QuicStreamFrame(offset=0, data=b"X")).data == b"X"
    assert slow.handle_frame(QuicStreamFrame(offset=0, data=b"A")).data == b"AB"
    print("QUIC receive buffers: stream 0 holds B, stream 4 delivers X, stream 0 delivers AB")


class Http3Endpoint(QuicConnectionProtocol):
    def __init__(self, quic, stream_handler=None):
        super().__init__(quic, stream_handler)
        self.connection = quic
        self.http = H3Connection(quic)
        self.alpn = None
        self.paths = {}
        self.responses = asyncio.Queue()

    def quic_event_received(self, event):
        if isinstance(event, HandshakeCompleted):
            self.alpn = event.alpn_protocol
        for http_event in self.http.handle_event(event):
            if self.connection.configuration.is_client:
                self.responses.put_nowait(http_event)
                continue
            if isinstance(http_event, HeadersReceived):
                self.paths[http_event.stream_id] = dict(http_event.headers)[b":path"]
            if isinstance(http_event, (HeadersReceived, DataReceived)) and http_event.stream_ended:
                sid = http_event.stream_id
                self.http.send_headers(sid, [(b":status", b"200")])
                self.http.send_data(sid, self.paths.pop(sid), end_stream=True)

    def request(self, port, method, path, end_stream):
        sid = self.connection.get_next_available_stream_id()
        self.http.send_headers(sid, [
            (b":method", method), (b":scheme", b"https"),
            (b":authority", f"localhost:{port}".encode()), (b":path", path),
        ], end_stream=end_stream)
        self.transmit()
        return sid


async def h3_streams(pki):
    loop = asyncio.get_running_loop()
    server_config = QuicConfiguration(is_client=False, alpn_protocols=["h3"])
    server_config.load_cert_chain(pki.chain, pki.key)
    server_transport, server = await loop.create_datagram_endpoint(
        lambda: QuicServer(configuration=server_config, create_protocol=Http3Endpoint),
        local_addr=("127.0.0.1", 0),
    )
    server_addr = server_transport.get_extra_info("sockname")
    try:
        client_config = QuicConfiguration(is_client=True, alpn_protocols=["h3"], server_name="localhost")
        client_config.load_verify_locations(cafile=str(pki.root))
        quic = QuicConnection(configuration=client_config)
        client_transport, client = await loop.create_datagram_endpoint(
            lambda: Http3Endpoint(quic), local_addr=("127.0.0.1", 0),
        )
        try:
            udp_socket = client_transport.get_extra_info("socket")
            assert udp_socket.type & socket.SOCK_DGRAM
            client.connect(server_addr)
            await client.wait_connected()
            assert client.alpn == "h3"
            slow = client.request(server_addr[1], b"POST", b"/slow", False)
            fast = client.request(server_addr[1], b"GET", b"/fast", True)
            bodies = {slow: b"", fast: b""}
            finished = []
            while len(finished) < 2:
                event = await client.responses.get()
                if isinstance(event, HeadersReceived):
                    assert dict(event.headers)[b":status"] == b"200"
                if isinstance(event, DataReceived):
                    bodies[event.stream_id] += event.data
                if isinstance(event, (HeadersReceived, DataReceived)) and event.stream_ended:
                    finished.append(event.stream_id)
                    if event.stream_id == fast:
                        client.http.send_data(slow, b"done", end_stream=True)
                        client.transmit()
            assert (slow, fast) == (0, 4)
            assert finished == [fast, slow] and bodies == {slow: b"/slow", fast: b"/fast"}
            print("ALPN=h3 one UDP/QUIC connection, status=200, finished=4:/fast -> 0:/slow")
        finally:
            client.close()
            try:
                await asyncio.wait_for(client.wait_closed(), timeout=2)
            finally:
                client_transport.close()
    finally:
        server.close()
    show_ordered_delivery()
