"""Internal TLS fixture for the approved, bounded performance suite."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from ssl import PROTOCOL_TLS_SERVER, SSLContext


class Target(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/.well-known/opspilot-sandbox":
            body = Path("/target/proof").read_bytes()
            self.send_response(200)
        elif self.path == "/workload":
            body = b"synthetic workload fixture"
            self.send_response(200)
        elif self.path == "/guardrail":
            body = b"synthetic unavailable fixture"
            self.send_response(503)
        elif self.path == "/redirect":
            body = b"synthetic redirect fixture"
            self.send_response(302)
            self.send_header("Location", "https://m7-target:8443/forbidden")
        else:
            body = b"this path must never be requested"
            self.send_response(404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 8443), Target)
    tls = SSLContext(PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/target/tls.crt", "/target/tls.key")
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
