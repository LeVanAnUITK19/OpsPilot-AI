"""Exercise the M1 contract through the disposable Compose web origin."""

import json
import os
from http.cookiejar import CookieJar
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4

ORIGIN = os.environ.get("OPSPILOT_TEST_ORIGIN", "http://127.0.0.1:8080")
ADMIN = "m1-admin@example.com"
FIXTURE_PASSWORD = "local-fixture-" + uuid4().hex
FOREIGN_WORKSPACE = "25715a9d-b9b1-4340-bc92-e9219ebef56e"
FOREIGN_PROJECT = "4fd2ee2c-7c50-415b-85a2-297ac5021fab"
FOREIGN_ENVIRONMENT = "e0684137-be30-4660-a16e-05f8fa357261"


class Client:
    def __init__(self) -> None:
        self.jar = CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.jar))
        self.csrf = ""

    def request(
        self,
        path: str,
        status: int,
        *,
        method: str = "GET",
        body: dict[str, object] | None = None,
        origin: str | None = ORIGIN,
        csrf: str | None = None,
        code: str | None = None,
    ) -> dict[str, Any]:
        headers = {}
        if method != "GET":
            if origin is not None:
                headers["Origin"] = origin
            token = self.csrf if csrf is None else csrf
            if token:
                headers["X-CSRF-Token"] = token
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body).encode()
        request = Request(f"{ORIGIN}/api/v1{path}", data=payload, method=method, headers=headers)
        try:
            response = self.opener.open(request, timeout=15)
        except HTTPError as error:
            response = error

        with response:
            actual = response.code
            if actual != status:
                raise AssertionError(f"{method} {path}: expected {status}, received {actual}")
            content: dict[str, Any] = {} if status == 204 else json.load(response)
            request_id = response.headers["X-Request-ID"]
            assert request_id
            assert response.headers["Cache-Control"] == "no-store"
            if status >= 400:
                assert content["error"]["request_id"] == request_id
                if code:
                    assert content["error"]["code"] == code, (path, content["error"]["code"])
            if path == "/auth/login" and status == 200:
                cookie = response.headers.get("Set-Cookie", "")
                assert "HttpOnly" in cookie and "SameSite=lax" in cookie
                assert ("Secure" in cookie) == ORIGIN.startswith("https:")
            if status == 429:
                assert int(response.headers["Retry-After"]) > 0
        return content

    def login(self, email: str, password: str = FIXTURE_PASSWORD) -> dict[str, Any]:
        result = self.request(
            "/auth/login", 200, method="POST", body={"email": email, "password": password}
        )
        self.csrf = result["csrf_token"]
        assert set(result) == {"user", "csrf_token", "expires_at"}
        assert set(result["user"]) == {"id", "email", "active", "memberships"}
        assert result["user"]["email"] == email.lower()
        return result["user"]

    def cookie(self) -> str:
        return next(cookie.value or "" for cookie in self.jar if cookie.name == "opspilot_session")


def query(path: str, **params: object) -> str:
    return f"{path}?{urlencode(params)}"


def ids(page: dict[str, Any]) -> set[str]:
    assert page["total"] == len(page["items"])
    return {item["id"] for item in page["items"]}


def main() -> None:
    admin = Client()
    anonymous = Client()
    admin_password = os.environ["OPSPILOT_TEST_ADMIN_PASSWORD"]
    anonymous.request("/workspaces", 401, code="AUTH_REQUIRED")
    anonymous.request(
        "/auth/login",
        401,
        method="POST",
        body={"email": ADMIN, "password": FIXTURE_PASSWORD},
        code="INVALID_CREDENTIALS",
    )
    anonymous.request(
        "/auth/login",
        403,
        method="POST",
        body={"email": ADMIN, "password": admin_password},
        origin="http://untrusted.example.com",
        code="CSRF_FAILED",
    )

    admin_record = admin.login(ADMIN, admin_password)
    first_cookie = admin.cookie()
    original_csrf = admin.csrf
    refreshed = admin.request("/auth/me", 200)["csrf_token"]
    assert first_cookie and refreshed != original_csrf
    assert first_cookie not in json.dumps(admin_record)
    workspace_page = admin.request("/workspaces", 200)
    assert workspace_page["total"] == 1
    workspace = workspace_page["items"][0]["id"]
    admin.request(query("/projects", workspace_id=FOREIGN_WORKSPACE), 404, code="NOT_FOUND")
    admin.request(query("/environments", project_id=FOREIGN_PROJECT), 404, code="NOT_FOUND")
    admin.request(
        "/admin/environment-grants",
        404,
        method="PUT",
        code="NOT_FOUND",
        body={
            "user_id": admin_record["id"],
            "environment_id": FOREIGN_ENVIRONMENT,
            "enabled": True,
        },
    )
    projects = query("/projects", workspace_id=workspace)
    project_payload = {"workspace_id": workspace, "name": "Isolation Project"}
    admin.request(
        "/projects", 403, method="POST", body=project_payload, csrf="", code="CSRF_FAILED"
    )
    admin.request(
        "/projects", 403, method="POST", body=project_payload, origin=None, code="CSRF_FAILED"
    )
    admin.request(
        "/projects",
        403,
        method="POST",
        body=project_payload,
        origin="http://untrusted.example.com",
        code="CSRF_FAILED",
    )

    project = admin.request(
        "/projects", 201, method="POST", body=project_payload, csrf=original_csrf
    )
    admin.request("/projects", 409, method="POST", body=project_payload)
    hidden = admin.request(
        "/projects", 201, method="POST", body={"workspace_id": workspace, "name": "Other Project"}
    )
    environment_query = query("/environments", project_id=project["id"])
    environment_ids = []
    for name in ("Sandbox A", "Sandbox B"):
        created = admin.request(
            "/environments",
            201,
            method="POST",
            body={"project_id": project["id"], "name": name, "stage": "SANDBOX"},
        )
        environment_ids.append(created["id"])
    assert len(set(environment_ids)) == 2
    assert set(environment_ids) == ids(admin.request(environment_query, 200))
    assert admin.request(query("/projects", workspace_id=workspace, size=1), 200)["total"] == 2
    admin.request(
        query("/projects", workspace_id=workspace, size=101), 422, code="VALIDATION_ERROR"
    )
    admin.request(
        f"/admin/users/{admin_record['id']}",
        409,
        method="PATCH",
        body={"workspace_id": workspace, "active": False},
        code="INVALID_STATE",
    )
    print("TC-33 and TC-34: bootstrap, scoped lists, unique project name, two sandbox environments")

    clients = []
    for position, environment in enumerate(environment_ids):
        for role in ("OPERATOR", "APPROVER"):
            email = f"m1-{role.lower()}-{position}@example.com"
            user = admin.request(
                "/admin/users",
                201,
                method="POST",
                body={
                    "workspace_id": workspace,
                    "email": email,
                    "password": FIXTURE_PASSWORD,
                    "role": role,
                    "can_approve": False,
                },
            )
            client = Client()
            client.login(email)
            assert ids(client.request(projects, 200)) == set()
            client.request(environment_query, 404, code="NOT_FOUND")
            payload = {"user_id": user["id"], "environment_id": environment, "enabled": True}
            for _ in range(2):
                assert (
                    admin.request("/admin/environment-grants", 200, method="PUT", body=payload)
                    == payload
                )
            assert ids(client.request(projects, 200)) == {project["id"]}
            assert ids(client.request(environment_query, 200)) == {environment}
            client.request(query("/environments", project_id=hidden["id"]), 404, code="NOT_FOUND")
            client.request(query("/projects", workspace_id=str(uuid4())), 404, code="NOT_FOUND")
            client.request(
                "/environments",
                403,
                method="POST",
                body={"project_id": project["id"], "name": "Denied", "stage": "SANDBOX"},
                code="FORBIDDEN",
            )
            client.request(query("/admin/users", workspace_id=workspace), 403, code="FORBIDDEN")
            client.request(
                "/admin/environment-grants", 403, method="PUT", body=payload, code="FORBIDDEN"
            )
            clients.append((client, user, payload))
    print("TC-02: four scoped accounts, 404 outside scope and 403 for unauthorized writes")

    client, user, grant = clients[0]
    admin.request("/admin/environment-grants", 200, method="PUT", body={**grant, "enabled": False})
    client.request(environment_query, 404, code="NOT_FOUND")
    assert ids(client.request(projects, 200)) == set()
    for other, _, other_grant in clients[1:]:
        assert ids(other.request(environment_query, 200)) == {other_grant["environment_id"]}
    user_path = f"/admin/users/{user['id']}"
    admin.request(user_path, 200, method="PATCH", body={"workspace_id": workspace, "active": False})
    client.request("/auth/me", 401, code="AUTH_REQUIRED")
    client.request(
        "/auth/login",
        401,
        method="POST",
        body={"email": user["email"], "password": FIXTURE_PASSWORD},
        code="INVALID_CREDENTIALS",
    )
    admin.request(user_path, 200, method="PATCH", body={"workspace_id": workspace, "active": True})
    client.request("/auth/me", 401, code="AUTH_REQUIRED")
    print("TC-35: grant revoke is immediate; disable revokes the session permanently")

    stale = Client()
    for cookie in admin.jar:
        stale.jar.set_cookie(cookie)
    admin.login(ADMIN, admin_password)
    assert admin.cookie() != first_cookie
    stale.request("/auth/me", 401, code="AUTH_REQUIRED")
    admin.request("/auth/logout", 204, method="POST")
    admin.request("/auth/me", 401, code="AUTH_REQUIRED")
    for _ in range(21):
        try:
            anonymous.request(
                "/auth/login",
                401,
                method="POST",
                body={"email": "m1-rate-limit@example.com", "password": FIXTURE_PASSWORD},
            )
        except AssertionError as error:
            if "received 429" not in str(error):
                raise
            anonymous.request(
                "/auth/login",
                429,
                method="POST",
                body={"email": "m1-rate-limit@example.com", "password": FIXTURE_PASSWORD},
                code="RATE_LIMITED",
            )
            break
    else:
        raise AssertionError("The account was not rate limited")
    print("TC-01: opaque cookie, fresh CSRF, login rate limit, rotation and logout")


if __name__ == "__main__":
    main()
