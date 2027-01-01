"""Regression: Bedrock reasoning_content must not reach Anthropic/OpenAI.

Ergo Converse stores ``redacted_content`` as bytes. Replaying that block
through ChatAnthropic raises ``TypeError: Object of type bytes is not JSON
serializable``, which ``call_model`` turns into ``답변을 찾지 못하였습니다.``.
"""

import json

from langchain_anthropic import ChatAnthropic
from langchain_anthropic.chat_models import _format_messages
from langchain_aws import ChatBedrock, ChatBedrockConverse
from langchain_core.messages import AIMessage, HumanMessage
from langchain_openai import ChatOpenAI

import chat


_REDACTED = b"rsn_test_redacted_reasoning_bytes"


def _ergo_summary_message() -> AIMessage:
    return AIMessage(
        content=[
            {
                "type": "reasoning_content",
                "reasoning_content": {"redacted_content": _REDACTED},
            },
            {"type": "text", "text": "지금까지 자료 22건을 정리했어요."},
        ],
        id="ergo-summary",
    )


def test_strip_removes_reasoning_content_bytes_and_keeps_text():
    original = _ergo_summary_message()
    history = [
        HumanMessage(content="지금까지 대화 내용 요약해줘"),
        original,
        HumanMessage(content="명시적으로 지시하기 전에 노트로 저장하지 말아요"),
    ]

    stripped = chat.strip_bedrock_reasoning_for_anthropic_openai(history)

    assert stripped[1].content == "지금까지 자료 22건을 정리했어요."
    assert original.content[0]["reasoning_content"]["redacted_content"] == _REDACTED
    json.dumps(stripped[1].content)


def test_strip_keeps_tool_calls_when_reasoning_is_removed():
    msg = AIMessage(
        content=[
            {
                "type": "reasoning_content",
                "reasoning_content": {"redacted_content": _REDACTED},
            },
            {
                "type": "tool_use",
                "id": "toolu_1",
                "name": "recall_memory",
                "input": {"action": "retrieve"},
            },
        ],
        tool_calls=[
            {
                "name": "recall_memory",
                "args": {"action": "retrieve"},
                "id": "toolu_1",
                "type": "tool_call",
            }
        ],
    )

    stripped = chat.strip_bedrock_reasoning_for_anthropic_openai([msg])[0]

    assert stripped.tool_calls[0]["name"] == "recall_memory"
    assert all(
        not (isinstance(block, dict) and block.get("type") == "reasoning_content")
        for block in stripped.content
    )


def test_anthropic_format_rejects_bytes_until_stripped():
    raw = [_ergo_summary_message()]
    try:
        _system, formatted = _format_messages(raw)
        json.dumps(formatted)
        raised = False
    except TypeError as exc:
        raised = "bytes" in str(exc)
    assert raised

    stripped = chat.strip_bedrock_reasoning_for_anthropic_openai(raw)
    _system, formatted = _format_messages(stripped)
    payload = json.dumps(formatted, ensure_ascii=False)
    assert "reasoning_content" not in payload
    assert "지금까지 자료 22건을 정리했어요." in payload


def test_uses_anthropic_or_openai_chat_detects_gateway_models():
    anthropic = ChatAnthropic(model="claude-sonnet-5-6", api_key="test")
    openai = ChatOpenAI(model="gpt-5.6", api_key="test")
    converse = ChatBedrockConverse(
        model="us.amazon.ergo-1.0",
        region_name="us-west-2",
        provider="amazon",
    )
    invoke = ChatBedrock(
        model_id="us.anthropic.claude-sonnet-4-5-20250929-v1:0",
        region_name="us-west-2",
        provider="anthropic",
    )

    assert chat.uses_anthropic_or_openai_chat(anthropic) is True
    assert chat.uses_anthropic_or_openai_chat(anthropic.bind_tools([])) is True
    assert chat.uses_anthropic_or_openai_chat(openai) is True
    assert chat.uses_anthropic_or_openai_chat(invoke) is True
    assert chat.uses_anthropic_or_openai_chat(converse) is False
