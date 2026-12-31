"""Synthetic School 21, Telegram Bot API and SMTP endpoints for the e2e stack.

`python -m tests.e2e.fakes certs DIR` writes a throwaway CA and server certificate.
`python -m tests.e2e.fakes serve` runs the fake services; every value is synthetic.
"""

import ipaddress
import json
import os
import socket
import ssl
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CALLS: list[dict] = []
STUDENTS: dict[str, dict] = {}
MAILS: list[dict] = []
LOCK = threading.Lock()


def certs(directory: str, hosts: list[str]) -> None:
    out = Path(directory)
    now = datetime.now(UTC)

    def build(name, key, issuer, issuer_key, extensions):
        builder = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(hours=1))
            .not_valid_after(now + timedelta(days=2))
        )
        for extension, critical in extensions:
            builder = builder.add_extension(extension, critical)
        return builder.sign(issuer_key, hashes.SHA256())

    ca_key, key = (
        ec.generate_private_key(ec.SECP256R1()),
        ec.generate_private_key(ec.SECP256R1()),
    )
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "21ID e2e CA")])
    ca = build(
        ca_name,
        ca_key,
        ca_name,
        ca_key,
        [
            (x509.BasicConstraints(ca=True, path_length=0), True),
            (
                x509.KeyUsage(
                    True, False, False, False, False, True, True, False, False
                ),
                True,
            ),
            (x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False),
        ],
    )
    server = build(
        x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hosts[0])]),
        key,
        ca_name,
        ca_key,
        [
            (x509.SubjectAlternativeName([x509.DNSName(h) for h in hosts]), False),
            (x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False),
            (
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                False,
            ),
        ],
    )
    pem = serialization.Encoding.PEM
    (out / "ca.pem").write_bytes(ca.public_bytes(pem))
    (out / "server.pem").write_bytes(server.public_bytes(pem))
    (out / "server.key").write_bytes(
        key.private_bytes(
            pem,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    # The key is throwaway and the volume is private to this stack.
    for path in out.iterdir():
        path.chmod(0o644)


def context() -> ssl.SSLContext:
    directory = Path(os.environ["E2E_CERTS"])
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(directory / "server.pem", directory / "server.key")
    return tls


def fields_of(headers, body: bytes) -> dict:
    kind = headers.get("Content-Type", "")
    if kind.startswith("application/json"):
        return json.loads(body or b"{}")
    if kind.startswith("multipart/"):
        message = message_from_bytes(
            b"Content-Type: " + kind.encode() + b"\r\n\r\n" + body
        )
        values = {
            part.get_param("name", header="content-disposition"): part.get_payload(
                decode=True
            ).decode(errors="replace")
            for part in message.get_payload()
        }
    else:
        values = dict(parse_qsl(body.decode()))
    for name, value in values.items():
        if value[:1] in ("{", "["):
            values[name] = json.loads(value)
    return values


def telegram(method: str, fields: dict):
    """Answer a Bot API call the way Telegram would, and record it."""
    with LOCK:
        message_id = int(fields.get("message_id") or len(CALLS) + 1)
        CALLS.append({"method": method, "fields": fields, "message_id": message_id})
    chat_id = int(fields.get("chat_id") or 0)
    bot = {"id": 1000000, "is_bot": True, "first_name": "E2E", "username": "e2e_bot"}
    if method == "getMe":
        return bot
    if method.startswith(("send", "edit", "copy", "forward")):
        return {
            "message_id": message_id,
            "date": int(time.time()),
            "chat": {"id": chat_id, "type": "private"},
            "from": bot,
            "text": str(fields.get("text", "")),
        }
    return True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status: int, payload=None) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def route(self, verb: str) -> None:
        path = urlsplit(self.path).path
        body = self.body() if verb == "POST" else b""
        if path.startswith("/bot"):
            method = path.rsplit("/", 1)[-1]
            result = telegram(method, fields_of(self.headers, body))
            return self.reply(200, {"ok": True, "result": result})
        if path.endswith("/protocol/openid-connect/token"):
            return self.reply(
                200,
                {
                    "access_token": "synthetic-access",
                    "refresh_token": "synthetic-refresh",
                },
            )
        if "/v1/participants/" in path:
            login = unquote(path.split("/v1/participants/", 1)[1]).split("/")[0]
            student = STUDENTS.get(login)
            if path.endswith("/workstation") or not student:
                return self.reply(404, {"message": "not found"})
            return self.reply(200, student)
        # Test control, reachable only on the plain port inside the private network.
        if self.server.server_port == 8081:
            if path == "/_calls":
                return self.reply(200, CALLS)
            if path == "/_mails":
                return self.reply(200, MAILS)
            if path == "/_students" and verb == "POST":
                student = json.loads(body)
                STUDENTS[student["login"]] = student
                return self.reply(200, {})
            if path == "/_health":
                return self.reply(200, {})
        return self.reply(404, {"message": "not found"})


def smtp_session(connection: socket.socket, tls: ssl.SSLContext) -> None:
    """Just enough SMTP for STARTTLS, AUTH and one message at a time."""
    stream = connection.makefile("rb")

    def send(line: str) -> None:
        connection.sendall((line + "\r\n").encode())

    send("220 fake ESMTP")
    recipients: list[str] = []
    secure = False
    while line := stream.readline().decode(errors="replace").strip():
        command = line.split(" ", 1)[0].upper()
        if command in ("EHLO", "HELO"):
            send("250-fake")
            send("250 AUTH PLAIN LOGIN" if secure else "250 STARTTLS")
        elif command == "STARTTLS":
            send("220 go ahead")
            connection = tls.wrap_socket(connection, server_side=True)
            stream = connection.makefile("rb")
            secure = True
        elif command == "AUTH":
            parts = line.split()
            if parts[1].upper() == "LOGIN":
                for _ in range(2 if len(parts) == 2 else 1):
                    send("334 ")
                    stream.readline()
            elif len(parts) == 2:
                send("334 ")
                stream.readline()
            send("235 accepted")
        elif command == "RCPT":
            recipients.append(line.split(":", 1)[1].strip(" <>"))
            send("250 ok")
        elif command == "DATA":
            send("354 end with .")
            data = bytearray()
            while (chunk := stream.readline()) not in (b".\r\n", b""):
                data.extend(chunk)
            MAILS.append({"to": recipients, "data": data.decode(errors="replace")})
            recipients = []
            send("250 queued")
        elif command == "QUIT":
            send("221 bye")
            break
        else:
            send("250 ok")
    connection.close()


def smtp(tls: ssl.SSLContext) -> None:
    server = socket.create_server(("0.0.0.0", 587))
    while True:
        connection, _ = server.accept()
        threading.Thread(
            target=smtp_session, args=(connection, tls), daemon=True
        ).start()


def serve() -> None:
    tls = context()
    threading.Thread(target=smtp, args=(tls,), daemon=True).start()
    secured = ThreadingHTTPServer(("0.0.0.0", 443), Handler)
    secured.socket = tls.wrap_socket(secured.socket, server_side=True)
    threading.Thread(target=secured.serve_forever, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8081), Handler).serve_forever()


if __name__ == "__main__":
    if sys.argv[1:2] == ["certs"]:
        names = [os.environ[name] for name in ("E2E_APP_HOST", "E2E_AUTH_HOST")] + [
            "fake",
            "api.telegram.org",
            "platform.21-school.ru",
        ]
        for name in names:
            try:
                ipaddress.ip_address(name)
            except ValueError:
                continue
            raise SystemExit("e2e hosts must be DNS names")
        certs(sys.argv[2], names)
    else:
        serve()
