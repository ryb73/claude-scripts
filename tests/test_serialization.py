import json

from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, ToolUseBlock

from claude_scripts.serialization import serialize_message


def test_serialize_message_wraps_assistant_message_in_envelope():
    message = AssistantMessage(
        content=[
            TextBlock(text="hello"),
            ToolUseBlock(id="tool-1", name="Read", input={"file_path": "/x"}),
        ],
        model="claude-sonnet-5",
    )

    line = serialize_message(message, query="plan")
    parsed = json.loads(line)

    assert "\n" not in line
    assert parsed["query"] == "plan"
    assert parsed["type"] == "AssistantMessage"
    assert parsed["message"]["model"] == "claude-sonnet-5"
    assert parsed["message"]["content"] == [
        {"type": "TextBlock", "text": "hello"},
        {
            "type": "ToolUseBlock",
            "id": "tool-1",
            "name": "Read",
            "input": {"file_path": "/x"},
        },
    ]


def test_serialize_message_tags_query_name():
    message = ResultMessage(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=1,
        session_id="s",
    )

    parsed = json.loads(serialize_message(message, query="filename"))

    assert parsed["query"] == "filename"
    assert parsed["type"] == "ResultMessage"
    assert parsed["message"]["session_id"] == "s"


def test_serialize_message_falls_back_to_repr_for_unserializable_values():
    message = AssistantMessage(
        content=[ToolUseBlock(id="t", name="Write", input={"value": {1, 2}})],
        model="claude-sonnet-5",
    )

    parsed = json.loads(serialize_message(message, query="plan"))

    assert parsed["message"]["content"][0]["input"] == {"value": "{1, 2}"}
