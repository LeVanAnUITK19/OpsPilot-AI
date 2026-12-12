import asyncio
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import aiohttp

from opspilot.connectors.providers import RESOURCE_NAME
from opspilot.connectors.transport import ConnectorError, Policy, Reader, reader
from opspilot.core.errors import ApiError
from opspilot.modules.integrations.models import Integration, Resource
from opspilot.modules.integrations.schemas import Config

MARKER = "opspilot.io/restart-id"
MARKER_PATH = "/spec/template/metadata/annotations"
ALLOW_LABEL = "opspilot.io/restart-allowed"
GITOPS_KEYS = ("argocd.argoproj.io/", "kustomize.toolkit.fluxcd.io/", "helm.toolkit.fluxcd.io/")


@dataclass(frozen=True)
class Deployment:
    version: str
    annotations: dict[str, str] | None
    ready: bool

    @property
    def marker(self) -> str | None:
        return self.annotations.get(MARKER) if self.annotations is not None else None


def deployment_path(resource: Resource) -> str:
    if (
        resource.kind != "Deployment"
        or not RESOURCE_NAME.fullmatch(resource.name)
        or not RESOURCE_NAME.fullmatch(resource.namespace)
    ):
        raise ApiError(403, "POLICY_DENIED", "The resource is outside restart scope.")
    return f"/apis/apps/v1/namespaces/{resource.namespace}/deployments/{resource.name}"


def inspect_deployment(obj: dict[str, Any], resource: Resource, *, for_write: bool) -> Deployment:
    metadata, spec, status = obj.get("metadata"), obj.get("spec"), obj.get("status", {})
    if (
        obj.get("kind") != "Deployment"
        or not isinstance(metadata, dict)
        or not isinstance(spec, dict)
        or not isinstance(status, dict)
    ):
        raise ConnectorError("capability", "INVALID_RESOURCE")
    if (
        metadata.get("uid") != resource.external_uid
        or metadata.get("namespace") != resource.namespace
        or metadata.get("name") != resource.name
    ):
        raise ConnectorError("policy", "TARGET_CHANGED")
    labels, annotations = metadata.get("labels", {}), metadata.get("annotations", {})
    if not isinstance(labels, dict) or not isinstance(annotations, dict):
        raise ConnectorError("capability", "INVALID_RESOURCE")
    if for_write and (
        labels.get(ALLOW_LABEL) != "true"
        or metadata.get("deletionTimestamp") is not None
        or metadata.get("ownerReferences")
        or spec.get("paused")
        or any(key.startswith(GITOPS_KEYS) for key in labels.keys() | annotations.keys())
        or labels.get("app.kubernetes.io/managed-by") in {"ArgoCD", "argocd", "Flux", "flux"}
    ):
        raise ConnectorError("policy", "POLICY_DENIED")
    template = spec.get("template", {})
    template_meta = template.get("metadata", {}) if isinstance(template, dict) else None
    marker_map = template_meta.get("annotations") if isinstance(template_meta, dict) else None
    version, generation = metadata.get("resourceVersion"), metadata.get("generation")
    if (
        not isinstance(version, str)
        or not version
        or (marker_map is not None and not isinstance(marker_map, dict))
    ):
        raise ConnectorError("capability", "INVALID_RESOURCE")
    desired, observed = spec.get("replicas", 1), status.get("observedGeneration", 0)
    ready = (
        type(desired) is int
        and desired > 0
        and type(observed) is int
        and type(generation) is int
        and observed >= generation
        and all(
            status.get(key, 0) == desired
            for key in ("updatedReplicas", "readyReplicas", "availableReplicas", "replicas")
        )
    )
    return Deployment(version, marker_map, ready)


async def observe(
    policy: Policy,
    integration: Integration,
    ref: str | None,
    resource: Resource,
    *,
    for_write: bool = False,
) -> Deployment:
    config = Config(namespace_allowlist=[resource.namespace])
    target = policy.select(resource.environment_id, "KUBERNETES", integration.endpoint, config, ref)
    async with asyncio.timeout(5), reader(policy, target, ref) as client:
        result = await client.read(deployment_path(resource), {})
        return inspect_deployment(result, resource, for_write=for_write)


async def restart(
    client: Reader,
    resource: Resource,
    observed: Deployment,
    action_id: UUID,
) -> tuple[str, str | None]:
    if observed.annotations is None:
        annotation: dict[str, object] = {
            "op": "add",
            "path": MARKER_PATH,
            "value": {MARKER: str(action_id)},
        }
    else:
        annotation = {
            "op": "add",
            "path": MARKER_PATH + "/opspilot.io~1restart-id",
            "value": str(action_id),
        }
    patch = [
        {"op": "test", "path": "/metadata/uid", "value": resource.external_uid},
        {"op": "test", "path": "/metadata/resourceVersion", "value": observed.version},
        annotation,
    ]
    try:
        async with client.session.patch(
            client.origin + deployment_path(resource),
            json=patch,
            headers={"Content-Type": "application/json-patch+json"},
            allow_redirects=False,
        ) as reply:
            if reply.status == 200:
                return "SUCCEEDED", None
            if reply.status in {400, 401, 403, 404, 409, 415, 422}:
                return "FAILED", "TARGET_CHANGED" if reply.status in {
                    409,
                    422,
                } else "PATCH_REJECTED"
    except (aiohttp.ClientError, TimeoutError):
        pass
    # A timeout, connection loss or server error can follow a committed write.
    return "UNKNOWN", "PATCH_OUTCOME_UNKNOWN"
