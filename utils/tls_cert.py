"""Self-signed TLS certificate helper for LAN HTTPS (unlocks browser WebCodecs HEVC).

Chrome/Edge disable WebCodecs (``VideoDecoder``) and Clipboard API on plain
``http://<LAN-IP>`` origins because they are not Secure Contexts. Running with
``HTTPS_ENABLED=1`` serves Flask (and Vite dev server) over HTTPS using the
private certificate pair in ``certs/server.crt`` + ``certs/server.key``.

Regenerate with your current LAN IP at any time:
    python -m utils.tls_cert --force
"""

from __future__ import annotations

import ipaddress
import os
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Tuple

from utils.logging_setup import get_logger

_log = get_logger(__name__)
_ROOT = Path(__file__).resolve().parent.parent


def detect_lan_ips() -> list[str]:
    """Best-effort detection of non-loopback IPv4 addresses on this host."""
    ips: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                ips.append(ip)
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def ensure_self_signed_cert(
    cert_path: Path | str | None = None,
    key_path: Path | str | None = None,
    *,
    extra_hosts: Iterable[str] = (),
    include_lan: bool = True,
    force: bool = False,
) -> Tuple[Path, Path]:
    """Return ``(cert_path, key_path)``, generating a self-signed SAN cert if absent."""
    c_path = Path(cert_path) if cert_path else (_ROOT / "certs" / "server.crt")
    k_path = Path(key_path) if key_path else (_ROOT / "certs" / "server.key")
    if not c_path.is_absolute():
        c_path = _ROOT / c_path
    if not k_path.is_absolute():
        k_path = _ROOT / k_path

    if not force and c_path.exists() and k_path.exists():
        return c_path, k_path

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    c_path.parent.mkdir(parents=True, exist_ok=True)
    k_path.parent.mkdir(parents=True, exist_ok=True)

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    dns_names: set[str] = {"localhost"}
    ip_addrs: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = {
        ipaddress.IPv4Address("127.0.0.1"),
        ipaddress.IPv6Address("::1"),
    }

    env_hosts = [
        h.strip()
        for h in (os.environ.get("HTTPS_CERT_HOSTS", "") or "").split(",")
        if h.strip()
    ]
    lan_items = detect_lan_ips() if include_lan else []
    for item in [*lan_items, *env_hosts, *extra_hosts]:
        try:
            ip_addrs.add(ipaddress.ip_address(item))
        except ValueError:
            if item:
                dns_names.add(item)

    san_entries: list[x509.GeneralName] = [
        *(x509.DNSName(d) for d in sorted(dns_names)),
        *(x509.IPAddress(ip) for ip in sorted(ip_addrs, key=str)),
    ]

    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "WebAppFlaskauto-iOS Dev"),
            x509.NameAttribute(NameOID.COMMON_NAME, "WebAppFlaskauto-iOS LAN"),
        ]
    )
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )

    k_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    c_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    _log.info(
        "generated self-signed TLS cert at %s (SANs: %s)",
        c_path,
        ", ".join([*sorted(dns_names), *(str(ip) for ip in sorted(ip_addrs, key=str))]),
    )
    return c_path, k_path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate self-signed LAN TLS cert")
    parser.add_argument("--cert", default="certs/server.crt")
    parser.add_argument("--key", default="certs/server.key")
    parser.add_argument("--hosts", default="", help="Extra comma-separated IPs or hostnames")
    parser.add_argument("--no-lan", action="store_true", help="Exclude host LAN IPs (safe for committing)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing cert/key")
    ns = parser.parse_args()
    extras = [h.strip() for h in ns.hosts.split(",") if h.strip()]
    cert_file, key_file = ensure_self_signed_cert(
        ns.cert, ns.key, extra_hosts=extras, include_lan=not ns.no_lan, force=ns.force
    )
    print(f"TLS cert ready:\n  cert: {cert_file}\n  key : {key_file}")
