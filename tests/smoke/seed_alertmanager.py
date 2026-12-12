"""Queue one synthetic alert in the disposable Alertmanager's real v2 API."""

import json
import sys
import time
from datetime import UTC, datetime, timedelta
from urllib.request import Request, urlopen

for _ in range(30):
    try:
        with urlopen("http://alertmanager:9093/-/ready", timeout=2):
            break
    except OSError:
        time.sleep(1)
else:
    raise SystemExit("Disposable Alertmanager did not start")

now = datetime.now(UTC)
release = sys.argv[1:] == ["--release"]
request = Request(
    "http://alertmanager:9093/api/v2/alerts",
    data=json.dumps(
        [
            {
                "labels": {
                    "alertname": "SandboxReleaseAlert" if release else "DiskPressure",
                    "namespace": "demo-a",
                    "severity": "critical",
                    **({"service": "restart-fixture"} if release else {}),
                },
                "annotations": {"summary": "Synthetic controlled test"},
                "startsAt": (now - timedelta(seconds=20)).isoformat(),
                "endsAt": (now + timedelta(minutes=3)).isoformat(),
                "generatorURL": "https://fixture.invalid/ignored",
            }
        ]
    ).encode(),
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urlopen(request, timeout=5) as response:
    assert response.status == 200
