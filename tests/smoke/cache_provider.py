"""Isolated Redis INFO exporter and explicitly synthetic Cloudflare response fixture."""

import json
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from redis import Redis

cache = Redis(host="m6-redis", username="telemetry", password="fixture", socket_timeout=2)
zone = "2" * 32


class Handler(BaseHTTPRequestHandler):
    def send_payload(self, content: bytes, media_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        if self.server.server_port != 9100 or self.path != "/metrics":
            self.send_error(404)
            return
        stats = cache.info("stats")
        memory = cache.info("memory")
        metrics = {
            "redis_keyspace_hits_total": stats["keyspace_hits"],
            "redis_keyspace_misses_total": stats["keyspace_misses"],
            "redis_evicted_keys_total": stats["evicted_keys"],
            "redis_expired_keys_total": stats["expired_keys"],
            "redis_memory_used_bytes": memory["used_memory"],
        }
        self.send_payload(
            "".join(f"{key} {value}\n" for key, value in metrics.items()).encode(), "text/plain"
        )

    def do_POST(self) -> None:
        if self.server.server_port != 8443 or self.path != "/client/v4/graphql":
            self.send_error(404)
            return
        token = Path("/certificate/token").read_text().strip()
        if self.headers.get("Authorization") != f"Bearer {token}":
            self.send_error(403)
            return
        body = json.loads(self.rfile.read(min(int(self.headers["Content-Length"]), 8000)))
        query = body["query"]
        variables = body["variables"]
        if variables.get("zone") != zone or "mutation" in query:
            self.send_error(403)
            return
        result: dict[str, object] = {"zoneTag": zone}
        if query.lstrip().startswith("query CacheCapabilities"):
            result["settings"] = {
                "httpRequestsAdaptiveGroups": {
                    "enabled": True,
                    "availableFields": [
                        "count",
                        "dimensions_cacheStatus",
                        "dimensions_originResponseStatus",
                    ],
                    "maxPageSize": 128,
                    "maxDuration": 21600,
                    "notOlderThan": 2678400,
                }
            }
        elif query.lstrip().startswith("query CacheStatus"):
            result["series"] = [
                {
                    "count": count,
                    "dimensions": {"cacheStatus": status, "originResponseStatus": origin},
                }
                for count, status, origin in [
                    (30, "hit", 0),
                    (10, "miss", 200),
                    (50, "bypass", 200),
                ]
            ]
        else:
            self.send_error(400)
            return
        response = {"data": {"viewer": {"zones": [result]}}, "errors": None}
        self.send_payload(json.dumps(response).encode(), "application/json")


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", 9100), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    cdn = ThreadingHTTPServer(("0.0.0.0", 8443), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/certificate/ca.crt", "/certificate/server.key")
    cdn.socket = tls.wrap_socket(cdn.socket, server_side=True)
    cdn.serve_forever()


if __name__ == "__main__":
    main()
