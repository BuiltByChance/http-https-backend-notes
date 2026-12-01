"""Observe a Bearer challenge, an insufficient scope, and a permitted read over TLS."""

import argparse
from http.client import HTTPSConnection
from pathlib import Path
import secrets
import ssl
from tempfile import TemporaryDirectory

from web import Handler, serve


class Reports(Handler):
    def do_GET(self):
        if self.path != "/reports":
            self.reply(404)
            return
        challenge = 'Bearer realm="reports"'
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        scopes = self.server.grants.get(token) if scheme.lower() == "bearer" else None
        if scopes is None:
            if scheme.lower() == "bearer":
                challenge += ', error="invalid_token"'
            self.reply(401, headers={"WWW-Authenticate": challenge})
        elif "reports.read" not in scopes:
            self.reply(403, headers={"WWW-Authenticate": challenge + ', error="insufficient_scope", scope="reports.read"'})
        else:
            self.reply(200, b"report", {"Cache-Control": "no-store"})


def bearer():
    from transport.pki import create_pki

    limited, reader = secrets.token_urlsafe(18), secrets.token_urlsafe(18)
    with TemporaryDirectory() as directory:
        pki = create_pki(Path(directory))
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(pki.chain, pki.key)
        client = ssl.create_default_context(cafile=str(pki.root))
        with serve(Reports, grants={limited: set(), reader: {"reports.read"}}, tls_context=tls) as api:
            for label, token, expected, marker in (
                ("no token", None, 401, 'realm="reports"'),
                ("unknown token", "unissued", 401, 'error="invalid_token"'),
                ("limited scope", limited, 403, 'error="insufficient_scope"'),
                ("read scope", reader, 200, None),
            ):
                conn = HTTPSConnection("localhost", api.server_port, context=client, timeout=5)
                try:
                    headers = {"Authorization": "Bearer " + token} if token else {}
                    conn.request("GET", "/reports", headers=headers)
                    res = conn.getresponse()
                    body = res.read()
                    challenge = res.headers.get("WWW-Authenticate", "")
                    assert res.status == expected and (marker in challenge if marker else body == b"report")
                    print(f"bearer | {label} -> {res.status} {challenge or body.decode()}")
                finally:
                    conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", nargs="?", choices=["bearer"])
    parser.add_argument("--list", action="store_true")
    if parser.parse_args().list:
        print("bearer")
    else:
        bearer()
