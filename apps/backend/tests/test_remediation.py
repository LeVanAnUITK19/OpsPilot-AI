import asyncio
from uuid import uuid4

import aiohttp
import pytest

from opspilot.connectors.transport import ConnectorError
from opspilot.modules.integrations.models import Resource
from opspilot.modules.remediation.kubernetes import Deployment, inspect_deployment, restart


def resource() -> Resource:
    return Resource(
        namespace="demo-a", name="fixture", kind="Deployment", external_uid=str(uuid4())
    )


def document(item: Resource) -> dict[str, object]:
    return {
        "kind": "Deployment",
        "metadata": {
            "uid": item.external_uid,
            "namespace": item.namespace,
            "name": item.name,
            "generation": 5,
            "resourceVersion": "9",
            "labels": {"opspilot.io/restart-allowed": "true"},
        },
        "spec": {"replicas": 1, "template": {"metadata": {"annotations": {"preserve": "yes"}}}},
        "status": {
            "observedGeneration": 5,
            "updatedReplicas": 1,
            "readyReplicas": 1,
            "availableReplicas": 1,
            "replicas": 1,
        },
    }


def test_readiness_requires_latest_rollout_and_verified_uid() -> None:
    item = resource()
    doc = document(item)
    assert inspect_deployment(doc, item, for_write=True).ready
    doc["status"] = {"observedGeneration": 4, "readyReplicas": 1}
    assert not inspect_deployment(doc, item, for_write=True).ready
    with pytest.raises(ConnectorError, match="TARGET_CHANGED"):
        inspect_deployment(document(resource()), item, for_write=True)


def test_gitops_target_is_rejected() -> None:
    item = resource()
    doc = document(item)
    metadata = doc["metadata"]
    assert isinstance(metadata, dict)
    metadata["annotations"] = {"argocd.argoproj.io/tracking-id": "managed"}
    with pytest.raises(ConnectorError, match="POLICY_DENIED"):
        inspect_deployment(doc, item, for_write=True)


def test_ambiguous_transport_returns_unknown_after_one_fixed_patch() -> None:
    from typing import Any, cast

    from opspilot.connectors.transport import Reader

    proposals: list[dict[str, Any]] = []

    class ConnectionLost:
        async def __aenter__(self) -> None:
            raise aiohttp.ServerDisconnectedError()

        async def __aexit__(self, *exc: object) -> None:
            pass

    class Connection:
        def patch(self, url: str, **kwargs: Any) -> ConnectionLost:
            proposals.append({"url": url, **kwargs})
            return ConnectionLost()

    reader = Reader("https://kube.internal", cast(aiohttp.ClientSession, Connection()))
    item = resource()
    id = uuid4()
    outcome = asyncio.run(restart(reader, item, Deployment("22", {"keep": "true"}, True), id))
    assert outcome == ("UNKNOWN", "PATCH_OUTCOME_UNKNOWN")
    assert len(proposals) == 1
    assert proposals[0]["allow_redirects"] is False
    assert proposals[0]["json"] == [
        {"op": "test", "path": "/metadata/uid", "value": item.external_uid},
        {"op": "test", "path": "/metadata/resourceVersion", "value": "22"},
        {
            "op": "add",
            "path": "/spec/template/metadata/annotations/opspilot.io~1restart-id",
            "value": str(id),
        },
    ]
