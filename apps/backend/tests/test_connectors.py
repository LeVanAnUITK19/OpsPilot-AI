import asyncio
import json
import socket
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from opspilot.connectors.providers import kubernetes_list, selector
from opspilot.connectors.transport import ConnectorError, Policy, pin_target
from opspilot.modules.integrations.schemas import Config


def test_target_is_bound_to_environment_namespace_and_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = uuid4()
    path = Path("policy.json")
    origin = "https://prometheus.internal:9090"
    data = json.dumps(
        [
            {
                "environment_id": str(env),
                "origin": origin,
                "kind": "PROMETHEUS",
                "networks": ["10.10.0.0/24"],
                "namespaces": ["demo-a"],
                "secret_refs": ["local-vault://demo-a/prom", None],
            }
        ]
    ).encode()
    monkeypatch.setattr(Path, "read_bytes", lambda _: data)
    policy = Policy(path, None)
    config = Config(namespace_allowlist=["demo-a"])
    target = policy.select(env, "PROMETHEUS", origin, config, None)
    assert target.origin == origin
    with pytest.raises(ConnectorError, match="TARGET_NOT_AUTHORIZED"):
        policy.select(uuid4(), "PROMETHEUS", origin, config, None)
    with pytest.raises(ConnectorError, match="NAMESPACE_NOT_AUTHORIZED"):
        policy.select(env, "PROMETHEUS", origin, Config(namespace_allowlist=["demo-b"]), None)
    with pytest.raises(ConnectorError, match="CREDENTIAL_NOT_AUTHORIZED"):
        policy.select(env, "PROMETHEUS", origin, config, "local-vault://other/prom")


def test_dns_pins_an_approved_address_and_rejects_mixed_destinations() -> None:
    async def check() -> None:
        from opspilot.connectors.transport import Target

        target = Target.model_validate(
            {
                "environment_id": str(uuid4()),
                "kind": "LOKI",
                "origin": "https://loki.internal",
                "networks": ["10.4.0.0/24"],
                "namespaces": ["demo-a"],
                "secret_refs": [None],
            }
        )
        answer = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.4.0.21", 443))
        other = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        loop = asyncio.get_running_loop()
        with pytest.MonkeyPatch.context() as patch:
            lookup = AsyncMock(return_value=[answer])
            patch.setattr(loop, "getaddrinfo", lookup)
            pin = await pin_target(target)
            assert (await pin.resolve("loki.internal", 443))[0]["host"] == "10.4.0.21"
            lookup.return_value = [answer, other]
            with pytest.raises(ConnectorError, match="ADDRESS_NOT_AUTHORIZED"):
                await pin_target(target)

    asyncio.run(check())


def test_kubernetes_rejects_an_item_from_another_namespace() -> None:
    reader = AsyncMock()
    reader.read.return_value = {
        "items": [
            {
                "metadata": {
                    "uid": "fixture-id",
                    "name": "sample",
                    "namespace": "demo-b",
                }
            }
        ],
        "metadata": {},
    }
    with pytest.raises(ConnectorError, match="INVALID_PROVIDER_SCOPE"):
        asyncio.run(kubernetes_list(reader, "demo-a", "Deployment", 100))


def test_selector_quotes_values() -> None:
    assert selector({"service": 'quote"value', "namespace": "demo-a"}) == (
        '{namespace="demo-a",service="quote\\"value"}'
    )
