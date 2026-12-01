"""Run the transport experiments from the repository root or by absolute path."""

import argparse
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory


CASES = ("handshake", "trust", "alpn", "h1", "h2", "h3", "compression")


async def run(cases):
    from compression import compare
    from pki import create_pki
    from quic_lab import h3_streams
    from tcp import alpn, h1, h2_streams, handshake, trust

    tests = {"handshake": handshake, "trust": trust, "alpn": alpn,
             "h1": h1, "h2": h2_streams, "h3": h3_streams}
    with TemporaryDirectory(prefix="http-review-") as directory:
        pki = create_pki(Path(directory))
        for case in cases:
            if case == "compression":
                compare()
            else:
                await asyncio.wait_for(tests[case](pki), timeout=10)
            print(f"PASS {case}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES, nargs="?")
    parser.add_argument("--list", action="store_true", help="list experiment names")
    args = parser.parse_args()
    if args.list:
        print("\n".join(CASES))
    else:
        try:
            asyncio.run(run([args.case] if args.case else CASES))
        except ModuleNotFoundError as exc:
            raise SystemExit(
                f"{exc}. Install with: python -m pip install -r labs/transport/requirements.txt"
            ) from exc
