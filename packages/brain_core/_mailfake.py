# SPDX-License-Identifier: AGPL-3.0-only
"""In-process fake IMAP + SMTP servers for tests (never imported by production).

Only what the connection test needs: greeting, CAPABILITY, STARTTLS, LOGIN /
AUTH PLAIN, LOGOUT / QUIT. Every command verb received is recorded in
`.commands`, so a test can assert that nothing but the login handshake ran
(no SELECT / LIST / FETCH, no MAIL FROM / DATA).

Failure modes (`mode`): `ok`, `bad_password`, `app_password` (the Gmail-style
refusal text), `no_starttls`, `hang` (accept and never answer), `plain_only`.
"""
from __future__ import annotations

import base64
import datetime
import os
import shlex
import socket
import ssl
import tempfile
import threading
from typing import Dict, List, Optional

USER, PASSWORD = "user@mail.test", "s3cret-app-pw-1234"
HOST = "mail.test"


def make_cert():
    """(cert_pem, key_pem) self-signed for HOST (and a SAN mismatch helper)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
            .sign(key, hashes.SHA256()))
    return (cert.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()))


class _Base:
    def __init__(self, mode: str = "ok", implicit_tls: bool = True, cert=None):
        self.mode, self.implicit_tls = mode, implicit_tls
        self.commands: List[str] = []
        self.cert = cert or make_cert()
        self._dir = tempfile.mkdtemp()
        cp, kp = os.path.join(self._dir, "c.pem"), os.path.join(self._dir, "k.pem")
        open(cp, "wb").write(self.cert[0])
        open(kp, "wb").write(self.cert[1])
        self.server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.server_ctx.load_cert_chain(cp, kp)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self._stop = False
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def client_ctx(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context()
        ctx.load_verify_locations(cadata=self.cert[0].decode())
        return ctx

    def close(self):
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def _loop(self):
        while not self._stop:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c):
        try:
            c.settimeout(5)
            if self.mode == "hang":
                threading.Event().wait(6)
                return
            if self.implicit_tls:
                c = self.server_ctx.wrap_socket(c, server_side=True)
            if self.mode == "drip":                    # one byte of greeting every 0.3 s, forever
                for ch in (b"* OK drip drip drip drip drip drip drip drip drip drip drip drip " * 4):
                    c.sendall(bytes([ch]))
                    threading.Event().wait(0.3)
                return
            self.handle(c)
        except (OSError, ssl.SSLError):
            pass
        finally:
            try:
                c.close()
            except OSError:
                pass

    @staticmethod
    def _readline(f) -> Optional[str]:
        line = f.readline()
        return line.decode("utf-8", "replace").rstrip("\r\n") if line else None


class FakeIMAP(_Base):
    def handle(self, c):
        starttls_ok = (not self.implicit_tls) and self.mode != "no_starttls"
        caps = "IMAP4rev1" + (" STARTTLS" if starttls_ok else "")
        c.sendall(f"* OK [CAPABILITY {caps}] fake ready\r\n".encode())
        tls = self.implicit_tls
        f = c.makefile("rb")
        while True:
            line = self._readline(f)
            if line is None:
                return
            tag, _, rest = line.partition(" ")
            verb, _, args = rest.partition(" ")
            verb = verb.upper()
            self.commands.append(verb)
            if verb == "CAPABILITY":
                c.sendall(f"* CAPABILITY {caps}\r\n{tag} OK done\r\n".encode())
            elif verb == "STARTTLS" and starttls_ok and not tls:
                c.sendall(f"{tag} OK go ahead\r\n".encode())
                c = self.server_ctx.wrap_socket(c, server_side=True)
                f = c.makefile("rb")
                tls, caps = True, "IMAP4rev1"
            elif verb == "LOGIN":
                if not tls:                       # a client must never get here
                    self.commands.append("LOGIN-IN-CLEAR")
                try:
                    user, pw = shlex.split(args)
                except ValueError:
                    user = pw = ""
                if self.mode == "app_password":
                    c.sendall(f"{tag} NO [ALERT] Application-specific password required: "
                              f"https://support.google.com/mail/?p=InvalidSecondFactor\r\n".encode())
                elif self.mode == "bad_password" or (user, pw) != (USER, PASSWORD):
                    c.sendall(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials\r\n".encode())
                else:
                    c.sendall(f"{tag} OK [CAPABILITY IMAP4rev1] logged in\r\n".encode())
            elif verb == "LOGOUT":
                c.sendall(f"* BYE bye\r\n{tag} OK done\r\n".encode())
                return
            else:
                c.sendall(f"{tag} BAD unexpected\r\n".encode())


class FakeSMTP(_Base):
    def handle(self, c):
        c.sendall(b"220 mail.test fake ready\r\n")
        tls = self.implicit_tls
        f = c.makefile("rb")
        while True:
            line = self._readline(f)
            if line is None:
                return
            verb, _, args = line.partition(" ")
            verb = verb.upper()
            self.commands.append(verb)
            if verb in ("EHLO", "HELO"):
                ext = ["250-mail.test"]
                if not tls and self.mode != "no_starttls":
                    ext.append("250-STARTTLS")
                ext.append("250 AUTH PLAIN")
                c.sendall(("\r\n".join(ext) + "\r\n").encode())
            elif verb == "STARTTLS" and not tls and self.mode != "no_starttls":
                c.sendall(b"220 go ahead\r\n")
                c = self.server_ctx.wrap_socket(c, server_side=True)
                f = c.makefile("rb")
                tls = True
            elif verb == "AUTH":
                if not tls:
                    self.commands.append("AUTH-IN-CLEAR")
                parts = args.split()
                try:
                    _, user, pw = base64.b64decode(parts[1]).decode().split("\0")
                except Exception:  # noqa: BLE001
                    user = pw = ""
                if self.mode == "app_password":
                    c.sendall(b"534-5.7.9 Application-specific password required.\r\n"
                              b"534 5.7.9 https://support.google.com/mail/?p=InvalidSecondFactor\r\n")
                elif self.mode == "bad_password" or (user, pw) != (USER, PASSWORD):
                    c.sendall(b"535 5.7.8 Authentication credentials invalid\r\n")
                else:
                    c.sendall(b"235 2.7.0 accepted\r\n")
            elif verb == "QUIT":
                c.sendall(b"221 bye\r\n")
                return
            else:
                c.sendall(b"502 not implemented\r\n")
