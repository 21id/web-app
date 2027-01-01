"""A tiny S3 and Telegram for the backup test. It checks the signature of every S3 request."""

import base64
import hashlib
import hmac
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

ROOT = Path(sys.argv[1])
KEY, SECRET = "test-key", 'test"secret+/='


def mac(key, text):
    return hmac.digest(key, text.encode(), "sha256")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def answer(self, status, body=b""):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def signed(self):
        found = re.fullmatch(
            r"AWS4-HMAC-SHA256 Credential=([^/]+)/(\d{8})/([^/]+)/s3/aws4_request, ?"
            r"SignedHeaders=([^,]+), ?Signature=([0-9a-f]{64})",
            self.headers.get("Authorization", ""),
        )
        if not found or found[1] != KEY:
            return False
        url = urlsplit(self.path)
        query = "&".join(
            f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}"
            for k, values in sorted(parse_qs(url.query, keep_blank_values=True).items())
            for v in values
        )
        headers = "".join(
            f"{n}:{' '.join(self.headers[n].split())}\n" for n in found[4].split(";")
        )
        payload = self.headers.get("x-amz-content-sha256", "")
        canonical = "\n".join(
            [self.command, url.path, query, headers, found[4], payload]
        )
        scope = f"{found[2]}/{found[3]}/s3/aws4_request"
        text = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                self.headers["x-amz-date"],
                scope,
                hashlib.sha256(canonical.encode()).hexdigest(),
            ]
        )
        key = mac(("AWS4" + SECRET).encode(), found[2])
        for part in (found[3], "s3", "aws4_request"):
            key = mac(key, part)
        return hmac.compare_digest(mac(key, text).hex(), found[5])

    def handle_s3(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(size)
        if self.path.startswith("/bot"):
            with (ROOT / "alerts").open("a") as file:
                file.write(parse_qs(body.decode())["text"][0] + "\n")
            return self.answer(200, b"{}")
        if not self.signed():
            return self.answer(403)
        url = urlsplit(self.path)
        folder = os.path.realpath(ROOT)
        target = os.path.realpath(os.path.join(folder, unquote(url.path).lstrip("/")))
        if not target.startswith(folder + os.sep):
            return self.answer(403)
        path = Path(target)
        if self.command == "PUT":
            digest = base64.b64encode(hashlib.md5(body).digest()).decode()
            if self.headers.get("Content-MD5") != digest or (ROOT / "broken").exists():
                return self.answer(400)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
            return self.answer(200)
        if self.command == "DELETE":
            path.unlink()
            return self.answer(204)
        prefix = parse_qs(url.query)["prefix"][0]
        keys = sorted(
            str(Path(folder, name).relative_to(path))
            for folder, _, names in os.walk(path)
            for name in names
        )
        rows = "".join(
            f"<Contents><Key>{k}</Key></Contents>" for k in keys if k.startswith(prefix)
        )
        return self.answer(200, f"<ListBucketResult>{rows}</ListBucketResult>".encode())

    do_GET = do_PUT = do_DELETE = do_POST = handle_s3


ThreadingHTTPServer(("127.0.0.1", 9000), Handler).serve_forever()
