"""Issue a short-lived localhost chain inside a caller-owned temporary directory."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


@dataclass
class LabPKI:
    root: Path
    chain: Path
    key: Path
    leaf: Path


def create_pki(directory: Path) -> LabPKI:
    now = datetime.now(timezone.utc)

    def issue(name, issuer=None, issuer_key=None, ca=False, path_length=None):
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        signer = issuer_key if issuer_key is not None else key
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer.subject if issuer else subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca, path_length), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), False)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True, content_commitment=False, key_encipherment=False,
                    data_encipherment=False, key_agreement=False, key_cert_sign=ca,
                    crl_sign=ca, encipher_only=False, decipher_only=False,
                ),
                critical=True,
            )
        )
        if not ca:
            builder = builder.add_extension(
                x509.SubjectAlternativeName([x509.DNSName("localhost")]), False
            ).add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
        return builder.sign(signer, hashes.SHA256()), key

    root, root_key = issue("Review Root", ca=True, path_length=1)
    intermediate, intermediate_key = issue(
        "Review Intermediate", root, root_key, ca=True, path_length=0
    )
    leaf, leaf_key = issue("localhost", intermediate, intermediate_key)
    pki = LabPKI(directory / "root.pem", directory / "chain.pem",
                 directory / "server-key.pem", directory / "leaf.pem")
    pem = serialization.Encoding.PEM
    pki.root.write_bytes(root.public_bytes(pem))
    pki.leaf.write_bytes(leaf.public_bytes(pem))
    pki.chain.write_bytes(leaf.public_bytes(pem) + intermediate.public_bytes(pem))
    pki.key.write_bytes(leaf_key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ))
    return pki
