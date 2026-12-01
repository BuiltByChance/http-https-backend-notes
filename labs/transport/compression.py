"""Round-trip a repeated field section with HPACK and QPACK."""

import hpack
import pylsqpack


def compare():
    fields = [(b":method", b"GET"), (b":path", b"/catalog"), (b"x-locale", b"zh-CN")]
    h_encoder, h_decoder = hpack.Encoder(), hpack.Decoder()
    sizes = []
    for _ in range(2):
        encoded = h_encoder.encode(fields)
        assert h_decoder.decode(encoded, raw=True) == fields
        sizes.append(len(encoded))
    assert sizes[1] < sizes[0]
    print(f"HPACK field blocks: {sizes[0]} -> {sizes[1]} bytes")

    q_encoder = pylsqpack.Encoder()
    q_decoder = pylsqpack.Decoder(1024, 4)
    q_decoder.feed_encoder(q_encoder.apply_settings(1024, 4))
    waited = []
    for sid in (0, 4):
        instructions, encoded = q_encoder.encode(sid, fields)
        # Deliver the field section first to make a real dynamic-table dependency visible.
        try:
            ack, decoded = q_decoder.feed_header(sid, encoded)
        except pylsqpack.StreamBlocked:
            waited.append(sid)
            assert sid in q_decoder.feed_encoder(instructions)
            ack, decoded = q_decoder.resume_header(sid)
        else:
            q_decoder.feed_encoder(instructions)
        assert decoded == fields
        q_encoder.feed_decoder(ack)
        print(f"QPACK stream={sid} fields={len(encoded)} bytes, "
              f"encoder instructions={len(instructions)} bytes, waited={sid in waited}")
    assert waited == [4]
