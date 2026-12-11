"""Verify the API through the same origin as the Compose web service."""

import argparse
import json
from urllib.error import HTTPError
from urllib.request import urlopen


def check(base_url: str, endpoint: str, expected_status: int) -> None:
    url = f"{base_url}/api/v1/health/{endpoint}"
    try:
        response = urlopen(url, timeout=10)
    except HTTPError as error:
        response = error

    with response:
        status = response.code
        body = json.load(response)
        request_id = response.headers["X-Request-ID"]

    if status != expected_status:
        raise SystemExit(f"{endpoint}: expected HTTP {expected_status}, got {status}")
    if expected_status == 200:
        if body != {"status": "OK"}:
            raise SystemExit(f"{endpoint}: unexpected health response")
    elif body.get("error", {}).get("code") != "DEPENDENCY_UNAVAILABLE" or (
        not request_id or body["error"].get("request_id") != request_id
    ):
        raise SystemExit(f"{endpoint}: unexpected error envelope")
    print(f"{endpoint}: HTTP {status}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--unavailable", action="store_true")
    options = parser.parse_args()

    check(options.base_url, "live", expected_status=200)
    check(options.base_url, "ready", expected_status=503 if options.unavailable else 200)


if __name__ == "__main__":
    main()
}
