import asyncio
import json
import math
import re
from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import UUID
from xml.etree import ElementTree

from botocore.auth import SigV4Auth  # type: ignore[import-untyped]
from botocore.awsrequest import AWSRequest  # type: ignore[import-untyped]
from botocore.credentials import Credentials  # type: ignore[import-untyped]
from pydantic import Field, SecretStr, StringConstraints, ValidationError

from opspilot.connectors.transport import AwsScope, ConnectorError, Policy, Reader, Target, reader
from opspilot.modules.identity.schemas import Input

AwsOperation = Literal["AssumeRole", "DescribeInstanceStatus", "GetMetricStatistics"]
MetricTemplate = Literal["EC2_STATUS", "CPU_USAGE", "NETWORK_BYTES", "ALB_ERROR_RATE"]
OPERATIONS: dict[AwsOperation, tuple[str, str]] = {
    "AssumeRole": ("sts", "2011-06-15"),
    "DescribeInstanceStatus": ("ec2", "2016-11-15"),
    "GetMetricStatistics": ("monitoring", "2010-08-01"),
}
STAMP = "%Y-%m-%dT%H:%M:%SZ"


class Signer(Input):
    access_key_id: Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{16,128}$")]
    secret_access_key: SecretStr = Field(min_length=16, max_length=128)
    session_token: SecretStr | None = Field(default=None, min_length=16, max_length=8192)


def invalid() -> ConnectorError:
    return ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")


def moment(value: object) -> datetime | None:
    try:
        time = datetime.fromisoformat(value) if isinstance(value, str) and len(value) < 40 else None
        return time.astimezone(UTC) if time and time.tzinfo else None
    except ValueError:
        return None


async def github(
    client: Reader,
    target: Target,
    start: datetime,
    end: datetime,
) -> list[dict[str, object]]:
    scope = target.github
    if scope is None:
        raise ConnectorError("policy", "REPOSITORY_NOT_AUTHORIZED")
    identity = await client.read(f"/repos/{scope.repository}", {})
    if (
        identity.get("id") != scope.repository_id
        or str(identity.get("full_name", "")).lower() != scope.repository.lower()
    ):
        raise ConnectorError("policy", "REPOSITORY_NOT_AUTHORIZED")
    rows = await client.github_deployments(scope.repository, scope.deployment_environment)
    found: list[dict[str, object]] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("environment") != scope.deployment_environment:
            raise ConnectorError("policy", "INVALID_PROVIDER_SCOPE")
        at = moment(row.get("created_at"))
        sha = row.get("sha")
        if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}", sha) or at is None:
            raise invalid()
        if start <= at <= end:
            found.append(
                {
                    "repository": scope.repository,
                    "environment": scope.deployment_environment,
                    "observed_at": at.isoformat(),
                    "commit_sha": sha,
                    "commit_url": f"https://github.com/{scope.repository}/commit/{sha}",
                }
            )
    return found[:8]


def endpoint(target: Target, scope: AwsScope, service: str) -> Target:
    if target.origin == f"https://sts.{scope.region}.amazonaws.com":
        return target.model_copy(
            update={"origin": f"https://{service}.{scope.region}.amazonaws.com"}
        )
    return target


def parse_xml(raw: bytes) -> ElementTree.Element:
    if b"<!" in raw or b"\x00" in raw:
        raise invalid()
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        raise invalid() from None
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    return root


async def aws_query(
    policy: Policy,
    target: Target,
    reference: str,
    scope: AwsScope,
    signer: Signer,
    operation: AwsOperation,
    form: dict[str, str],
) -> ElementTree.Element:
    service, version = OPERATIONS[operation]
    route = endpoint(target, scope, service)
    payload = urlencode({**form, "Action": operation, "Version": version})
    request = AWSRequest(
        method="POST",
        url=route.origin + "/",
        data=payload,
        headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
        },
    )
    credentials = Credentials(
        signer.access_key_id,
        signer.secret_access_key.get_secret_value(),
        signer.session_token.get_secret_value() if signer.session_token else None,
    )
    SigV4Auth(credentials, service, scope.region).add_auth(request)
    async with reader(policy, route, reference) as client:
        raw = await client.signed_aws_query(payload, dict(request.headers.items()))
    root = parse_xml(raw)
    if root.tag != f"{operation}Response":
        raise invalid()
    return root


async def assume(policy: Policy, target: Target, ref: str) -> tuple[AwsScope, Signer]:
    scope = target.aws
    if scope is None:
        raise ConnectorError("policy", "AWS_SCOPE_UNAVAILABLE")
    try:
        source = Signer.model_validate_json(policy.secret(ref))
    except ValidationError:
        raise ConnectorError("auth", "CREDENTIAL_UNAVAILABLE") from None
    form = {
        "RoleArn": scope.role_arn,
        "RoleSessionName": "OpsPilotReadOnly",
        "DurationSeconds": "900",
        # Limit permissions even when the role's configured policy is broader.
        "Policy": json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": ["ec2:DescribeInstanceStatus", "cloudwatch:GetMetricStatistics"],
                        "Resource": "*",
                        "Condition": {"StringEquals": {"aws:RequestedRegion": scope.region}},
                    }
                ],
            },
            separators=(",", ":"),
        ),
    }
    if scope.external_id_file:
        form["ExternalId"] = policy.secret("local-vault://" + scope.external_id_file)
    root = await aws_query(policy, target, ref, scope, source, "AssumeRole", form)
    account = scope.role_arn.split(":")[4]
    role = scope.role_arn.rsplit("/", 1)[1]
    arn = root.findtext("./AssumeRoleResult/AssumedRoleUser/Arn")
    if arn != f"arn:aws:sts::{account}:assumed-role/{role}/OpsPilotReadOnly":
        raise ConnectorError("policy", "INVALID_PROVIDER_SCOPE")
    data = root.find("./AssumeRoleResult/Credentials")
    if data is None:
        raise invalid()
    try:
        signer = Signer(
            access_key_id=data.findtext("AccessKeyId") or "",
            secret_access_key=SecretStr(data.findtext("SecretAccessKey") or ""),
            session_token=SecretStr(data.findtext("SessionToken") or ""),
        )
    except ValidationError:
        raise invalid() from None
    return scope, signer


async def instance_status(
    policy: Policy,
    target: Target,
    ref: str,
    scope: AwsScope,
    signer: Signer,
    instance: str,
) -> dict[str, object]:
    root = await aws_query(
        policy,
        target,
        ref,
        scope,
        signer,
        "DescribeInstanceStatus",
        {
            "InstanceId.1": instance,
            "IncludeAllInstances": "true",
        },
    )
    rows = root.findall("./instanceStatusSet/item")
    if not rows:
        return {}
    if len(rows) != 1 or rows[0].findtext("instanceId") != instance:
        raise ConnectorError("policy", "INVALID_PROVIDER_SCOPE")
    row = rows[0]
    state = row.findtext("instanceState/name")
    state = (
        state
        if state in {"pending", "running", "shutting-down", "terminated", "stopping", "stopped"}
        else "unknown"
    )

    def health(path: str) -> str:
        value = row.findtext(path)
        return (
            value
            if value in {"ok", "impaired", "initializing", "insufficient-data", "not-applicable"}
            else "unknown"
        )

    return {
        "state": state,
        "system_status": health("systemStatus/status"),
        "instance_status": health("instanceStatus/status"),
        "observed_at": datetime.now(UTC).isoformat(),
    }


async def cloudwatch(
    policy: Policy,
    target: Target,
    ref: str,
    scope: AwsScope,
    signer: Signer,
    start: datetime,
    end: datetime,
    dimension: tuple[str, str],
    metric: tuple[str, str, str],
) -> dict[str, float]:
    namespace, name, statistic = metric
    root = await aws_query(
        policy,
        target,
        ref,
        scope,
        signer,
        "GetMetricStatistics",
        {
            "Namespace": namespace,
            "MetricName": name,
            "Statistics.member.1": statistic,
            "Period": "300",
            "StartTime": start.astimezone(UTC).strftime(STAMP),
            "EndTime": end.astimezone(UTC).strftime(STAMP),
            "Dimensions.member.1.Name": dimension[0],
            "Dimensions.member.1.Value": dimension[1],
        },
    )
    points = root.findall("./GetMetricStatisticsResult/Datapoints/member")
    if len(points) > 13:
        raise invalid()
    result = {}
    for row in points:
        at = moment(row.findtext("Timestamp"))
        number = row.findtext(statistic)
        if at is None or number is None:
            raise invalid()
        try:
            value = float(number)
        except ValueError:
            raise invalid() from None
        if not start <= at < end:
            # CloudWatch rounds the requested start time down to a minute.
            continue
        key = at.isoformat()
        if key in result or not math.isfinite(value) or not 0 <= value <= 1e20:
            raise invalid()
        result[key] = value
    return dict(sorted(result.items()))


async def cloud_metrics(
    policy: Policy,
    target: Target,
    ref: str,
    resource: UUID,
    template: MetricTemplate,
    start: datetime,
    end: datetime,
) -> dict[str, object]:
    cfg = target.aws
    if cfg is None:
        raise ConnectorError("policy", "AWS_SCOPE_UNAVAILABLE")
    id = (
        cfg.load_balancers.get(resource)
        if template == "ALB_ERROR_RATE"
        else cfg.instances.get(resource)
    )
    if id is None:
        raise ConnectorError("policy", "AWS_RESOURCE_NOT_AUTHORIZED")
    scope, signer = await assume(policy, target, ref)
    if template == "EC2_STATUS":
        return await instance_status(policy, target, ref, scope, signer, id)
    dimension = ("LoadBalancer" if template == "ALB_ERROR_RATE" else "InstanceId", id)
    if template == "CPU_USAGE":
        data = await cloudwatch(
            policy,
            target,
            ref,
            scope,
            signer,
            start,
            end,
            dimension,
            ("AWS/EC2", "CPUUtilization", "Average"),
        )
        return {"cpu_percent": data} if data else {}
    if template == "NETWORK_BYTES":
        received, sent = await asyncio.gather(
            *(
                cloudwatch(
                    policy,
                    target,
                    ref,
                    scope,
                    signer,
                    start,
                    end,
                    dimension,
                    ("AWS/EC2", name, "Sum"),
                )
                for name in ("NetworkIn", "NetworkOut")
            )
        )
        return {"received_bytes": received, "sent_bytes": sent} if received or sent else {}
    errors, requests = await asyncio.gather(
        *(
            cloudwatch(
                policy,
                target,
                ref,
                scope,
                signer,
                start,
                end,
                dimension,
                ("AWS/ApplicationELB", name, "Sum"),
            )
            for name in ("HTTPCode_ELB_5XX_Count", "RequestCount")
        )
    )
    ratios = {
        at: errors[at] / volume
        for at, volume in requests.items()
        if at in errors and 0 < volume and errors[at] <= volume
    }
    return {"elb_5xx_ratio": ratios} if ratios else {}
