"""Unit tests for SEP-2640 host verification (lazy load / digest / frontmatter)."""

from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mcp_skills  # noqa: E402


def _skill_md(name: str = "my-vaults", description: str = "vault notes") -> bytes:
    text = (
        f"---\nname: {name}\ndescription: {description}\n---\n\n"
        f"# {name}\n\nbody\n"
    )
    return text.encode("utf-8")


class VerifySkillMdBytesTest(unittest.TestCase):
    def test_ok_with_manifest(self):
        raw = _skill_md()
        uri = "skill://my-vaults/SKILL.md"
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        resources = [{"uri": uri, "digest": digest, "size": len(raw)}]
        fm, body = mcp_skills.verify_skill_md_bytes(
            raw,
            uri=uri,
            resources=resources,
            expected_frontmatter={"name": "my-vaults", "description": "vault notes"},
        )
        self.assertEqual(fm["name"], "my-vaults")
        self.assertIn("body", body)

    def test_digest_mismatch_rejected(self):
        raw = _skill_md()
        uri = "skill://my-vaults/SKILL.md"
        resources = [
            {
                "uri": uri,
                "digest": "sha256:" + ("0" * 64),
                "size": len(raw),
            }
        ]
        with self.assertRaises(ValueError) as ctx:
            mcp_skills.verify_skill_md_bytes(
                raw,
                uri=uri,
                resources=resources,
                expected_frontmatter={"name": "my-vaults", "description": "vault notes"},
            )
        self.assertIn("digest mismatch", str(ctx.exception))

    def test_frontmatter_mismatch_rejected(self):
        raw = _skill_md(description="changed")
        uri = "skill://my-vaults/SKILL.md"
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        resources = [{"uri": uri, "digest": digest, "size": len(raw)}]
        with self.assertRaises(ValueError) as ctx:
            mcp_skills.verify_skill_md_bytes(
                raw,
                uri=uri,
                resources=resources,
                expected_frontmatter={"name": "my-vaults", "description": "vault notes"},
            )
        self.assertIn("frontmatter mismatch", str(ctx.exception))

    def test_size_mismatch_rejected(self):
        raw = _skill_md()
        uri = "skill://my-vaults/SKILL.md"
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        resources = [{"uri": uri, "digest": digest, "size": len(raw) - 1}]
        with self.assertRaises(ValueError) as ctx:
            mcp_skills.verify_skill_md_bytes(
                raw,
                uri=uri,
                resources=resources,
                expected_frontmatter={"name": "my-vaults", "description": "vault notes"},
            )
        self.assertIn("size mismatch", str(ctx.exception))


class ServerSupportsSkillsTest(unittest.TestCase):
    def test_extensions_dict(self):
        caps = {"extensions": {mcp_skills.SKILLS_EXTENSION_ID: {"directoryRead": False}}}
        self.assertTrue(mcp_skills.server_supports_skills(caps))

    def test_extensions_none(self):
        class Caps:
            extensions = None

        self.assertFalse(mcp_skills.server_supports_skills(Caps()))

    def test_extensions_model_dump(self):
        class Extensions:
            def model_dump(self):
                return {mcp_skills.SKILLS_EXTENSION_ID: {}}

        class Caps:
            extensions = Extensions()

        self.assertTrue(mcp_skills.server_supports_skills(Caps()))


class DiscoverSkillsOnOpenClientTest(unittest.IsolatedAsyncioTestCase):
    async def test_skips_server_without_skills_extension(self):
        class Session:
            server_capabilities = {"extensions": {}}

            async def send_request(self, request, adapter):
                raise AssertionError("skills/list must not run without the extension")

        class Client:
            session = Session()
            server_capabilities = Session.server_capabilities

        entries = await mcp_skills.discover_skills_from_connected_client(
            Client(),
            "web_fetch",
            {"transport": "stdio", "command": "node"},
        )
        self.assertEqual(entries, [])

    async def test_lists_skills_on_existing_session(self):
        calls: list[str] = []

        class Session:
            server_capabilities = {
                "extensions": {mcp_skills.SKILLS_EXTENSION_ID: {}}
            }

            async def send_request(self, request, adapter):
                calls.append(getattr(request, "method", ""))
                return {
                    "skills": [
                        {
                            "uri": "skill://my-vaults/SKILL.md",
                            "frontmatter": {
                                "name": "my-vaults",
                                "description": "vault notes",
                            },
                            "resources": [],
                        }
                    ]
                }

        class Client:
            session = Session()
            server_capabilities = Session.server_capabilities

        entries = await mcp_skills.discover_skills_from_connected_client(
            Client(),
            "use-vault",
            {"transport": "http", "url": "https://example.invalid/mcp"},
        )
        self.assertEqual(calls, ["skills/list"])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["name"], "my-vaults")
        self.assertEqual(entries[0]["instructions"], "")
        self.assertEqual(entries[0]["server"], "use-vault")


class NegotiateMcpSessionTest(unittest.IsolatedAsyncioTestCase):
    async def test_prefers_discover(self):
        calls: list[str] = []

        class Session:
            protocol_version = "2026-07-28"

            async def discover(self):
                calls.append("discover")

                class Result:
                    supported_versions = ["2026-07-28"]

                return Result()

            async def initialize(self):
                calls.append("initialize")

        await mcp_skills._negotiate_mcp_session(Session())
        self.assertEqual(calls, ["discover"])

    async def test_falls_back_to_initialize(self):
        calls: list[str] = []

        class Session:
            async def discover(self):
                calls.append("discover")
                raise RuntimeError("METHOD_NOT_FOUND")

            async def initialize(self):
                calls.append("initialize")

        await mcp_skills._negotiate_mcp_session(Session())
        self.assertEqual(calls, ["discover", "initialize"])


class RegisterMcpSkillsLazyTest(unittest.TestCase):
    def test_register_defers_body(self):
        import skill

        # Isolate registry
        skill.skill_managers.pop("base", None)
        entries = [
            {
                "name": "my-vaults",
                "description": "vault notes",
                "instructions": "",
                "uri": "skill://my-vaults/SKILL.md",
                "server": "use-vault",
                "origin": "mcp:use-vault",
                "path": "mcp://use-vault/my-vaults",
                "connection": {"transport": "http", "url": "http://example.invalid"},
                "frontmatter": {"name": "my-vaults", "description": "vault notes"},
                "resources": [
                    {
                        "uri": "skill://my-vaults/SKILL.md",
                        "digest": "sha256:" + ("a" * 64),
                        "size": 10,
                    }
                ],
            }
        ]
        names = skill.register_mcp_skills(entries)
        self.assertEqual(len(names), 1)
        # Local skills/my-vaults may already occupy the bare name → server:name key.
        key = names[0]
        self.assertTrue(key == "my-vaults" or key.endswith(":my-vaults"))
        sm = skill.skill_managers["base"]
        registered = sm.get_skill(key)
        self.assertIsNotNone(registered)
        self.assertEqual(registered.instructions, "")
        self.assertEqual(registered.uri, "skill://my-vaults/SKILL.md")
        self.assertIsInstance(registered.connection, dict)


if __name__ == "__main__":
    unittest.main()
