"""Unit tests: vault + Documents URLs avoid CloudFront AccessDenied traps."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest import mock

_CLIENT_PATH = Path(__file__).resolve().parent / "context_client.py"
_SPEC = importlib.util.spec_from_file_location("agent_skills_aws_context_client", _CLIENT_PATH)
assert _SPEC and _SPEC.loader
_client = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_client)

CFG = {
    "sharing_url": "https://dg93knhm4zzwr.cloudfront.net",
    "ob_docs_url": "https://vault.my-agentic-ai.click",
    "ob_note_s3_bucket": "storage-for-ob-note-262976740991-us-west-2",
    "ob_note_s3_prefix": "kyopark2014@gmail.com/vault/",
    "region": "us-west-2",
    "s3_bucket": "storage-for-agent-skills-262976740991-us-west-2",
}

NOTE = "AI/Anthropic/claude-ai-mcp.md"
S3_URI = (
    "s3://storage-for-ob-note-262976740991-us-west-2/"
    f"kyopark2014@gmail.com/vault/{NOTE}"
)
BROKEN_CF = (
    "https://dg93knhm4zzwr.cloudfront.net/"
    "kyopark2014%40gmail.com/vault/AI/Anthropic/claude-ai-mcp.md"
)

DOC_MD_S3 = (
    "s3://storage-for-agent-skills-262976740991-us-west-2/"
    "ksdyb/documents/markdown/policy.md"
)


def test_vault_s3_uri_maps_to_note_viewer():
    url = _client._s3_uri_to_http(S3_URI, CFG["sharing_url"], cfg=CFG)
    assert url is not None
    assert url.startswith("https://vault.my-agentic-ai.click/?note=")
    assert "claude-ai-mcp.md" in url
    assert "cloudfront.net" not in url


def test_broken_cloudfront_vault_url_is_rewritten():
    url = _client._s3_uri_to_http(BROKEN_CF, CFG["sharing_url"], cfg=CFG)
    assert url is not None
    assert url.startswith("https://vault.my-agentic-ai.click/?note=")
    assert "cloudfront.net" not in url


def test_documents_markdown_s3_maps_to_api_viewer():
    url = _client._s3_uri_to_http(DOC_MD_S3, CFG["sharing_url"], cfg=CFG)
    assert (
        url
        == "https://dg93knhm4zzwr.cloudfront.net/api/documents/policy.md/markdown"
    )


def test_project_s3_uses_presigned_when_available():
    uri = (
        "s3://storage-for-agent-skills-262976740991-us-west-2/"
        "docs/agent-skills/sample.pdf"
    )
    with mock.patch.object(
        _client,
        "_presigned_get_for_s3",
        return_value="https://example.s3.us-west-2.amazonaws.com/docs/agent-skills/sample.pdf?X-Amz-Signature=abc",
    ):
        url = _client._s3_uri_to_http(uri, CFG["sharing_url"], cfg=CFG)
    assert url is not None
    assert "X-Amz-Signature=" in url
    assert "cloudfront.net" not in url


if __name__ == "__main__":
    test_vault_s3_uri_maps_to_note_viewer()
    test_broken_cloudfront_vault_url_is_rewritten()
    test_documents_markdown_s3_maps_to_api_viewer()
    test_project_s3_uses_presigned_when_available()
    print("ok")
