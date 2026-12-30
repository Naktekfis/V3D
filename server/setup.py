"""Provision HTTPS credentials and print the owner's Android local.properties entries."""

import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import secrets
import ssl
import stat
import subprocess
import tempfile
from urllib.parse import urlsplit

from server import sync_dir


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError("Credential directories must be private")


def install_secret(path, value):
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
            temp.write(value.encode() + b"\n")
            temp.flush()
            os.fsync(temp.fileno())
            os.link(temp.name, path)
        sync_dir(path.parent)
    if path.is_symlink() or stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise ValueError("Secret files must have mode 0600")
    return path.read_text().strip()


def provision(root):
    private = root / "private"
    data = root / "data"
    private_dir(private)
    private_dir(data)
    with (private / ".setup.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        tls = data / "tls"
        if not tls.exists():
            with tempfile.TemporaryDirectory(dir=data) as temporary:
                directory = Path(temporary) / "tls"
                directory.mkdir()
                subprocess.run([
                    "openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes",
                    "-sha256", "-days", "3650", "-subj", "/CN=abadi3d",
                    "-keyout", str(directory / "tls.priv"), "-out", str(directory / "tls.crt"),
                ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for path in directory.iterdir():
                    with path.open("rb") as file:
                        os.fsync(file.fileno())
                sync_dir(directory)
                directory.rename(tls)
                sync_dir(data)
        cert = tls / "tls.crt"
        key = tls / "tls.priv"
        if key.is_symlink() or stat.S_IMODE(key.stat().st_mode) != 0o600:
            raise ValueError("TLS private key must have mode 0600")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()
        for role in ("phone", "worker"):
            token = install_secret(private / f"{role}.token", secrets.token_urlsafe(32))
            checksum = hashlib.sha256(token.encode()).hexdigest()
            if install_secret(data / f"{role}.sha256", checksum) != checksum:
                raise ValueError("Existing token and digest do not match")
    return (private / "phone.token").read_text().strip(), fingerprint


def origin(value):
    url = urlsplit(value)
    try:
        port = url.port
    except ValueError:
        raise argparse.ArgumentTypeError("Invalid HTTPS port") from None
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path not in ("", "/") or url.query or url.fragment
            or port == 0 or any(c.isspace() for c in value)):
        raise argparse.ArgumentTypeError("Expected an HTTPS origin")
    return value.rstrip("/")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     epilog="Use invite.py to grant access to other phones.")
    parser.add_argument("--directory", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--url", type=origin, required=True)
    parser.add_argument("--vpn-url", type=origin)
    args = parser.parse_args()
    os.umask(0o077)
    phone, fingerprint = provision(args.directory)
    print(f"server.url={args.url}")
    if args.vpn_url:
        print(f"server.vpnUrl={args.vpn_url}")
    print(f"server.token={phone}")
    print(f"server.fingerprint={fingerprint}")


if __name__ == "__main__":
    main()
