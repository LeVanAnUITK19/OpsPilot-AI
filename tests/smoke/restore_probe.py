"""Probe authenticated state through the API connected to the recovered database."""

import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:8000/api/v1"


def request(path, status, *, login=None, cookie=None):
    if login:
        data = json.dumps(dict(zip(("email", "password"), login, strict=True))).encode()
        query = Request(
            BASE + path,
            data,
            {"Content-Type": "application/json", "Origin": os.environ["PUBLIC_ORIGIN"]},
        )
    else:
        query = Request(BASE + path, headers={"Cookie": cookie or ""})
    try:
        result = urlopen(query, timeout=5)
    except HTTPError as error:
        result = error
    with result:
        assert result.status == status
        return json.load(result), result.headers.get("Set-Cookie", "").split(";", 1)[0]


state = json.load(sys.stdin)
path = f"/incidents/{state['incident']}"
_, operator = request("/auth/login", 200, login=state["proposer"])
_, viewer = request("/auth/login", 200, login=state["viewer"])
record, _ = request(path, 200, cookie=operator)
assert record["status"] == "CLOSED" and record["environment_id"] == state["env"]
report, _ = request(path + "/report", 200, cookie=operator)
assert report["report_json"]["evidence"] and report["report_json"]["verifications"]
request(path, 404, cookie=viewer)
request(f"/incidents/{state['after_backup']}", 404, cookie=operator)
