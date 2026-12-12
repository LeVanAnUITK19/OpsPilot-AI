"""Synthetic HTTPS responses for fixed Cloudflare, GitHub and AWS read operations."""

import json
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from ssl import PROTOCOL_TLS_SERVER, SSLContext
from urllib.parse import parse_qs, urlsplit

ROOT = Path("/fixture-secrets")
ZONE = "8" * 32
INSTANCE = "i-" + "5" * 17
ACCOUNT = "000000000008"
ROLE = "OpsPilotReadOnly"


class Handler(BaseHTTPRequestHandler):
    def send(self, body: bytes, media_type: str = "application/json") -> None:
        self.send_response(200)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        address = urlsplit(self.path)
        repository = "/repos/fixture/approved"
        if (
            self.headers.get("Authorization") != "Bearer " + (ROOT / "github").read_text().strip()
            or self.headers.get("X-GitHub-Api-Version") != "2026-03-10"
        ):
            self.send_error(403)
        elif address.path == repository:
            self.send(json.dumps({"id": 800, "full_name": "fixture/approved"}).encode())
        elif address.path == repository + "/deployments" and parse_qs(address.query) == {
            "environment": ["sandbox"],
            "per_page": ["30"],
        }:
            self.send(
                json.dumps(
                    [
                        {
                            "environment": "sandbox",
                            "created_at": (datetime.now(UTC) - timedelta(minutes=2)).isoformat(),
                            "sha": "a" * 40,
                            "creator": {"email": "private@example.com"},
                        }
                    ]
                ).encode()
            )
        else:
            self.send_error(403)

    def do_POST(self) -> None:
        raw = self.rfile.read(min(int(self.headers["Content-Length"]), 16_000))
        if self.path == "/client/v4/graphql":
            self.cloudflare(raw)
        elif self.path == "/":
            self.aws(raw)
        else:
            self.send_error(403)

    def cloudflare(self, raw: bytes) -> None:
        payload = json.loads(raw)
        if (
            self.headers.get("Authorization") != "Bearer " + (ROOT / "waf").read_text().strip()
            or payload["variables"].get("zone") != ZONE
            or "mutation " in payload["query"]
        ):
            self.send_error(403)
            return
        query = payload["query"]
        result: dict[str, object] = {"zoneTag": ZONE}
        if "SecurityCapabilities" in query:
            params = {
                "enabled": True,
                "maxDuration": 3600,
                "maxPageSize": 100,
                "notOlderThan": 2678400,
            }
            result["settings"] = {
                "httpRequestsAdaptiveGroups": {**params, "availableFields": ["count"]},
                "firewallEventsAdaptiveGroups": {
                    **params,
                    "availableFields": [
                        "count",
                        "dimensions_source",
                        "dimensions_action",
                        "dimensions_ruleId",
                    ],
                },
            }
        elif "DefensiveWindows" in query:
            assert not any(name in query for name in ("clientIP", "userAgent", "clientRequestPath"))
            result["waf"] = [
                {
                    "count": 15,
                    "dimensions": {"action": "block", "source": "l7ddos", "ruleId": "b" * 32},
                },
                {
                    "count": 5,
                    "dimensions": {"action": "allow", "source": "waf", "ruleId": "c" * 32},
                },
            ]
            result["requests"] = [{"count": 120}]
        else:
            self.send(
                json.dumps({"errors": [{"message": "Optional analytics field missing."}]}).encode()
            )
            return
        self.send(json.dumps({"data": {"viewer": {"zones": [result]}}, "errors": None}).encode())

    def aws(self, raw: bytes) -> None:
        form = {key: values[0] for key, values in parse_qs(raw.decode("ascii")).items()}
        action = form.get("Action")
        service = {
            "AssumeRole": "sts",
            "DescribeInstanceStatus": "ec2",
            "GetMetricStatistics": "monitoring",
        }.get(action or "")
        source = json.loads((ROOT / "aws").read_text())
        session = json.loads((ROOT / "session").read_text())
        auth = self.headers.get("Authorization", "")
        key = source["access_key_id"] if action == "AssumeRole" else session["access_key_id"]
        if (
            not service
            or not auth.startswith("AWS4-HMAC-SHA256 Credential=" + key)
            or f"/us-east-1/{service}/aws4_request" not in auth
            or (
                action != "AssumeRole"
                and self.headers.get("X-Amz-Security-Token") != session["session_token"]
            )
        ):
            self.send_error(403)
            return
        if action == "AssumeRole":
            policy = json.loads(form.get("Policy", "{}"))
            expected = {
                "Effect": "Allow",
                "Action": ["ec2:DescribeInstanceStatus", "cloudwatch:GetMetricStatistics"],
                "Resource": "*",
                "Condition": {"StringEquals": {"aws:RequestedRegion": "us-east-1"}},
            }
            if (
                form.get("RoleArn") != f"arn:aws:iam::{ACCOUNT}:role/{ROLE}"
                or form.get("DurationSeconds") != "900"
                or policy.get("Statement") != [expected]
            ):
                self.send_error(403)
                return
            body = f"""<AssumeRoleResult><AssumedRoleUser>
            <Arn>arn:aws:sts::{ACCOUNT}:assumed-role/{ROLE}/OpsPilotReadOnly</Arn>
            </AssumedRoleUser><Credentials><AccessKeyId>{session["access_key_id"]}</AccessKeyId>
            <SecretAccessKey>{session["secret_access_key"]}</SecretAccessKey>
            <SessionToken>{session["session_token"]}</SessionToken></Credentials></AssumeRoleResult>"""
        elif action == "DescribeInstanceStatus":
            if form.get("InstanceId.1") != INSTANCE:
                self.send_error(403)
                return
            body = f"""<instanceStatusSet><item><instanceId>{INSTANCE}</instanceId>
            <instanceState><name>running</name></instanceState><systemStatus><status>ok</status>
            </systemStatus><instanceStatus><status>ok</status></instanceStatus></item></instanceStatusSet>"""
        elif (
            form.get("MetricName") == "CPUUtilization"
            and form.get("Dimensions.member.1.Value") == INSTANCE
        ):
            at = (datetime.now(UTC) - timedelta(minutes=3)).isoformat()
            body = f"""<GetMetricStatisticsResult><Datapoints><member><Timestamp>{at}</Timestamp>
            <Average>12.5</Average></member></Datapoints></GetMetricStatisticsResult>"""
        else:
            self.send_error(403)
            return
        self.send(f"<{action}Response>{body}</{action}Response>".encode(), "application/xml")


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 8443), Handler)
    tls = SSLContext(PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/fixture-secrets/tls.crt", "/fixture-secrets/tls.key")
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
