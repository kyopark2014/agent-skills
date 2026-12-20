"""Per-user Documents Knowledge Base data source under ``{project}-managed-kb``.

Creates a Managed Knowledge Base (type MANAGED) when missing, then a per-user S3
data source ``{project}-{user}-s3`` scoped to ``{user}/documents/markdown/``, and
starts an ingestion job after every Documents sync.

Access is IAM only: the app role calls Bedrock directly. ACL is not used.
"""

from __future__ import annotations

import json
import logging
import re
import time
import traceback
from typing import Any

import boto3
from botocore.exceptions import ClientError

from application import utils

logger = logging.getLogger("documents_kb")

_MARKDOWN_SUBDIR = "markdown"
_DEFAULT_PROJECT = "agent-skills"
_KB_SUFFIX = "-managed-kb"


def project_name() -> str:
    name = (utils.config.get("projectName") or "").strip()
    return name or _DEFAULT_PROJECT


def managed_kb_name() -> str:
    explicit = (utils.config.get("managed_knowledge_base_name") or "").strip()
    return explicit or f"{project_name()}{_KB_SUFFIX}"


def managed_kb_role_name() -> str:
    region = utils.bedrock_region or utils.region or "us-west-2"
    return f"role-managed-kb-for-{project_name()}-{region}"


def storage_user_segment(user_id: str | None) -> str:
    return utils.sanitize_user_path_segment(user_id) or "default"


def documents_markdown_prefix(user_id: str | None) -> str:
    return f"{storage_user_segment(user_id)}/documents/{_MARKDOWN_SUBDIR}/"


def documents_inclusion_prefixes(user_id: str | None) -> list[str]:
    return [documents_markdown_prefix(user_id)]


def _data_source_user_token(user_id: str | None) -> str:
    """Login id as a Bedrock data-source name fragment.

    Names must match ``([0-9a-zA-Z][_-]?){1,100}``, so ``@`` and ``.`` are
    spelled out (``alice@a.com`` -> ``alice-at-a-dot-com``) rather than dropped,
    keeping ``alice@a.com`` and ``alice@b.com`` distinct.
    """
    out: list[str] = []
    for ch in storage_user_segment(user_id):
        if ch.isascii() and ch.isalnum():
            out.append(ch)
        elif ch in "-_":
            out.append(ch)
        elif ch == "@":
            out.append("-at-")
        elif ch == ".":
            out.append("-dot-")
        else:
            out.append("-%x-" % ord(ch))
    return re.sub(r"-{2,}", "-", "".join(out))


def documents_data_source_name(user_id: str | None) -> str:
    name = f"{project_name()}-{_data_source_user_token(user_id)}-s3"
    return re.sub(r"[_-]{2,}", "-", name)[:100].rstrip("_-")


def _bedrock_agent():
    return boto3.client(
        service_name="bedrock-agent",
        region_name=utils.bedrock_region or utils.region,
    )


def _account_id() -> str:
    account_id = str(utils.accountId or utils.config.get("accountId") or "").strip()
    if not account_id:
        account_id = boto3.client("sts").get_caller_identity()["Account"]
    return account_id


def _bucket() -> str:
    bucket = (utils.s3_bucket or utils.config.get("s3_bucket") or "").strip()
    if not bucket:
        raise RuntimeError("s3_bucket is not configured")
    return bucket


# ---------------------------------------------------------------------------
# IAM role + Managed KB (created on first use)
# ---------------------------------------------------------------------------


def _ensure_managed_kb_role(bucket: str, account_id: str) -> str:
    iam = boto3.client("iam")
    role_name = managed_kb_role_name()
    region = utils.bedrock_region or utils.region or "us-west-2"
    trust = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "bedrock.amazonaws.com"},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {"aws:SourceAccount": account_id},
                    "ArnLike": {
                        "aws:SourceArn": (
                            f"arn:aws:bedrock:{region}:{account_id}:knowledge-base/*"
                        )
                    },
                },
            }
        ],
    }
    try:
        role_arn = iam.create_role(
            RoleName=role_name,
            AssumeRolePolicyDocument=json.dumps(trust),
            Description=f"Managed KB role for {project_name()} Documents",
        )["Role"]["Arn"]
        logger.info("Created Managed KB role: %s", role_name)
        time.sleep(8)  # IAM propagation before Bedrock assumes the role
    except ClientError as e:
        if e.response["Error"]["Code"] != "EntityAlreadyExists":
            raise
        iam.update_assume_role_policy(
            RoleName=role_name, PolicyDocument=json.dumps(trust)
        )
        role_arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]

    iam.put_role_policy(
        RoleName=role_name,
        PolicyName=f"bedrock-invoke-for-{project_name()}-managed-kb",
        PolicyDocument=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Sid": "BedrockInvoke",
                        "Effect": "Allow",
                        "Action": [
                            "bedrock:InvokeModel",
                            "bedrock:InvokeModelWithResponseStream",
                            "bedrock:GetInferenceProfile",
                            "bedrock:GetFoundationModel",
                            "bedrock:Rerank",
                        ],
                        "Resource": "*",
                    }
                ],
            }
        ),
    )
    iam.put_role_policy(
        RoleName=role_name,
        PolicyName=f"kb-s3-for-{project_name()}-managed-kb",
        PolicyDocument=json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Sid": "S3ListBucket",
                        "Effect": "Allow",
                        "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
                        "Resource": f"arn:aws:s3:::{bucket}",
                    },
                    {
                        "Sid": "S3GetObjects",
                        "Effect": "Allow",
                        "Action": ["s3:GetObject", "s3:GetObjectVersion"],
                        "Resource": f"arn:aws:s3:::{bucket}/*",
                    },
                ],
            }
        ),
    )
    return role_arn


def _find_kb_by_name(client, name: str) -> dict[str, Any] | None:
    token = None
    while True:
        kwargs: dict[str, Any] = {"maxResults": 100}
        if token:
            kwargs["nextToken"] = token
        resp = client.list_knowledge_bases(**kwargs)
        for item in resp.get("knowledgeBaseSummaries", []):
            if item.get("name") == name:
                return item
        token = resp.get("nextToken")
        if not token:
            return None


def _wait_kb_active(client, kb_id: str, timeout_sec: int = 600) -> None:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        status = client.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"][
            "status"
        ]
        if status == "ACTIVE":
            return
        if status == "FAILED":
            raise RuntimeError(f"Knowledge Base {kb_id} FAILED")
        time.sleep(10)
    raise TimeoutError(f"Knowledge Base {kb_id} not ACTIVE within {timeout_sec}s")


def ensure_managed_knowledge_base() -> str:
    """Return the Managed KB id, creating the KB (and its role) when missing."""
    configured = (utils.config.get("managed_knowledge_base_id") or "").strip()
    client = _bedrock_agent()
    if configured:
        try:
            details = client.get_knowledge_base(knowledgeBaseId=configured)[
                "knowledgeBase"
            ]
            if (
                details.get("knowledgeBaseConfiguration", {}).get("type") == "MANAGED"
                and details.get("status") in ("ACTIVE", "CREATING", "UPDATING")
            ):
                _wait_kb_active(client, configured)
                return configured
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceNotFoundException":
                raise

    name = managed_kb_name()
    existing = _find_kb_by_name(client, name)
    if existing:
        kb_id = existing["knowledgeBaseId"]
        details = client.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"]
        if details.get("knowledgeBaseConfiguration", {}).get("type") != "MANAGED":
            raise RuntimeError(
                f"Knowledge Base '{name}' ({kb_id}) exists but is not MANAGED"
            )
        _wait_kb_active(client, kb_id)
    else:
        bucket = _bucket()
        role_arn = _ensure_managed_kb_role(bucket, _account_id())
        resp = client.create_knowledge_base(
            name=name,
            description=f"Managed KB for {project_name()} Documents markdown",
            roleArn=role_arn,
            tags={project_name(): "true", "kb-type": "managed", "purpose": "documents"},
            knowledgeBaseConfiguration={
                "type": "MANAGED",
                "managedKnowledgeBaseConfiguration": {"embeddingModelType": "MANAGED"},
            },
        )
        kb_id = resp["knowledgeBase"]["knowledgeBaseId"]
        logger.info("Created Managed KB %s (%s)", name, kb_id)
        _wait_kb_active(client, kb_id)

    try:
        utils.persist_config_updates(
            {"managed_knowledge_base_id": kb_id, "managed_knowledge_base_name": name}
        )
    except Exception:
        logger.warning("Could not persist managed_knowledge_base_id", exc_info=True)
    utils.config["managed_knowledge_base_id"] = kb_id
    return kb_id


# ---------------------------------------------------------------------------
# Per-user data source + ingestion
# ---------------------------------------------------------------------------


def _parse_connector_params(connector: dict[str, Any]) -> dict[str, Any]:
    params = connector.get("connectorParameters") or {}
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except json.JSONDecodeError:
            params = {}
    return params if isinstance(params, dict) else {}


def _managed_ds_configuration(
    *, bucket: str, account_id: str, prefixes: list[str]
) -> dict[str, Any]:
    return {
        "type": "MANAGED_KNOWLEDGE_BASE_CONNECTOR",
        "managedKnowledgeBaseConnectorConfiguration": {
            "mediaExtractionConfiguration": {
                "imageExtractionConfiguration": {"imageExtractionStatus": "ENABLED"},
                "audioExtractionConfiguration": {"audioExtractionStatus": "ENABLED"},
                "videoExtractionConfiguration": {"videoExtractionStatus": "ENABLED"},
            },
            "deletionProtectionConfiguration": {"deletionProtectionStatus": "DISABLED"},
            "connectorParameters": {
                "type": "S3",
                "version": "1",
                "aclEnabled": False,
                "connectionConfiguration": {
                    "bucketName": bucket,
                    "bucketOwnerAccountId": account_id,
                },
                # Prefixes only: inclusionPatterns on .md yields scanned=0.
                "filterConfiguration": {"inclusionPrefixes": prefixes},
            },
        },
    }


def _wait_data_source_available(
    client, kb_id: str, ds_id: str, *, timeout_sec: int = 300
) -> None:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        status = (
            client.get_data_source(knowledgeBaseId=kb_id, dataSourceId=ds_id)
            .get("dataSource", {})
            .get("status")
            or ""
        )
        if status in ("AVAILABLE", "ACTIVE"):
            return
        if status in ("FAILED", "DELETE_UNSUCCESSFUL"):
            raise RuntimeError(f"Data source {ds_id} entered status: {status}")
        time.sleep(5)
    raise TimeoutError(f"Timed out waiting for data source {ds_id}")


def ensure_documents_data_source(user_id: str) -> dict[str, Any]:
    """Ensure ``{project}-{user}-s3`` exists for this user's markdown prefix."""
    kb_id = ensure_managed_knowledge_base()
    bucket = _bucket()
    account_id = _account_id()
    prefixes = documents_inclusion_prefixes(user_id)
    primary_prefix = documents_markdown_prefix(user_id)
    ds_name = documents_data_source_name(user_id)
    desired_cfg = _managed_ds_configuration(
        bucket=bucket, account_id=account_id, prefixes=prefixes
    )
    description = (
        f"Documents markdown for {storage_user_segment(user_id)} "
        f"(prefix={primary_prefix})"
    )
    client = _bedrock_agent()

    listed = client.list_data_sources(knowledgeBaseId=kb_id, maxResults=100)
    for summary in listed.get("dataSourceSummaries") or []:
        if (summary.get("name") or "") != ds_name:
            continue
        ds_id = summary["dataSourceId"]
        details = client.get_data_source(knowledgeBaseId=kb_id, dataSourceId=ds_id)[
            "dataSource"
        ]
        params = _parse_connector_params(
            details.get("dataSourceConfiguration", {}).get(
                "managedKnowledgeBaseConnectorConfiguration", {}
            )
        )
        filters = params.get("filterConfiguration") or {}
        existing_prefixes = list(filters.get("inclusionPrefixes") or [])
        connection = params.get("connectionConfiguration") or {}
        if (
            connection.get("bucketName") == bucket
            and sorted(existing_prefixes) == sorted(prefixes)
            and not filters.get("inclusionPatterns")
            and params.get("aclEnabled") is not True
        ):
            logger.info("Reusing Documents data source %s (%s)", ds_name, ds_id)
            return {
                "knowledge_base_id": kb_id,
                "data_source_id": ds_id,
                "data_source_name": ds_name,
                "prefix": primary_prefix,
                "created": False,
            }
        logger.warning("Documents data source %s mismatch; recreating", ds_id)
        client.delete_data_source(knowledgeBaseId=kb_id, dataSourceId=ds_id)
        for _ in range(60):
            ids = [
                x["dataSourceId"]
                for x in client.list_data_sources(
                    knowledgeBaseId=kb_id, maxResults=100
                ).get("dataSourceSummaries", [])
            ]
            if ds_id not in ids:
                break
            time.sleep(5)
        break

    logger.info("Creating Documents data source %s (prefixes=%s)", ds_name, prefixes)
    response = client.create_data_source(
        knowledgeBaseId=kb_id,
        name=ds_name,
        description=description,
        dataDeletionPolicy="RETAIN",
        dataSourceConfiguration=desired_cfg,
        vectorIngestionConfiguration={
            "parsingConfiguration": {"parsingStrategy": "SMART_PARSING"},
        },
    )
    ds_id = response["dataSource"]["dataSourceId"]
    _wait_data_source_available(client, kb_id, ds_id)
    return {
        "knowledge_base_id": kb_id,
        "data_source_id": ds_id,
        "data_source_name": ds_name,
        "prefix": primary_prefix,
        "created": True,
    }


def sync_documents_data_source(user_id: str) -> dict[str, Any] | None:
    """Ensure the per-user DS exists and start a KB ingestion job."""
    try:
        info = ensure_documents_data_source(user_id)
    except Exception:
        logger.error(
            "Failed to ensure Documents data source for %s: %s",
            user_id,
            traceback.format_exc(),
        )
        return None

    kb_id = info["knowledge_base_id"]
    ds_id = info["data_source_id"]
    try:
        client = _bedrock_agent()
        try:
            for status in ("STARTING", "IN_PROGRESS"):
                jobs = client.list_ingestion_jobs(
                    knowledgeBaseId=kb_id,
                    dataSourceId=ds_id,
                    maxResults=1,
                    filters=[
                        {"attribute": "STATUS", "operator": "EQ", "values": [status]}
                    ],
                    sortBy={"attribute": "STARTED_AT", "order": "DESCENDING"},
                )
                active = jobs.get("ingestionJobSummaries") or []
                if active:
                    job = active[0]
                    logger.info(
                        "Documents KB sync already running: %s status=%s",
                        job.get("ingestionJobId"),
                        job.get("status"),
                    )
                    return {
                        **info,
                        "ingestion_job_id": job.get("ingestionJobId"),
                        "status": job.get("status"),
                        "skipped_active": True,
                    }
        except Exception:
            logger.debug("list_ingestion_jobs failed; starting new job", exc_info=True)

        job = (
            client.start_ingestion_job(knowledgeBaseId=kb_id, dataSourceId=ds_id).get(
                "ingestionJob"
            )
            or {}
        )
        logger.info(
            "Documents KB sync started: ds=%s job=%s status=%s",
            info.get("data_source_name"),
            job.get("ingestionJobId"),
            job.get("status"),
        )
        return {
            **info,
            "ingestion_job_id": job.get("ingestionJobId"),
            "status": job.get("status"),
            "skipped_active": False,
        }
    except Exception:
        logger.error(
            "Failed to sync Documents data source %s: %s", ds_id, traceback.format_exc()
        )
        return None
