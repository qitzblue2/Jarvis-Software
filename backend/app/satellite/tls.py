"""TLS for the satellite link: a self-signed certificate that satellites pin by fingerprint.

No domain name or certificate authority is needed, so it works the same on a home
server and on a VPS. The Pi only trusts the exact certificate it was paired with.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import ssl
from pathlib import Path

from app.core import paths


def tls_dir() -> Path:
    return paths.ensure(paths.data_dir() / "satellites" / "tls", private=True)


def ensure_cert() -> tuple[Path, Path]:
    cert, key = tls_dir() / "cert.pem", tls_dir() / "key.pem"
    if cert.exists() and key.exists():
        return cert, key
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    pk = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "jarvis-satellite-server")])
    now = dt.datetime.now(dt.UTC)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(pk.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
         .not_valid_after(now + dt.timedelta(days=3650))
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
         .sign(pk, hashes.SHA256()))
    key.touch(mode=0o600)
    key.write_bytes(pk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    key.chmod(0o600)
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    return cert, key


def fingerprint() -> str:
    cert, _ = ensure_cert()
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    return "sha256:" + hashlib.sha256(der).hexdigest()


def server_context() -> ssl.SSLContext:
    cert, key = ensure_cert()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert), str(key))
    return ctx
