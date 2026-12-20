import json
from pathlib import Path

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ResultMessage,
    ServerToolUseBlock,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from claude_scripts.pretty import main
from claude_scripts.rendering import RenderState, render_message_pretty
from claude_scripts.serialization import serialize_message


def test_pretty_renders_serialized_messages_and_echoes_non_json_to_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    messages = [
        AssistantMessage(
            content=[
                ThinkingBlock(thinking="hmm", signature="s"),
                TextBlock(text="hello"),
                ToolUseBlock(id="t1", name="Read", input={"file_path": "/x"}),
            ],
            model="m",
        ),
        UserMessage(
            content=[ToolResultBlock(tool_use_id="t1", content="ok", is_error=False)]
        ),
        ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s",
            result="done",
        ),
    ]
    path = tmp_path / "run.jsonl"
    path.write_text(
        "podman build output\n\n"
        + "\n".join(serialize_message(m, query="plan") for m in messages)
        + "\n"
    )

    with pytest.raises(SystemExit) as exit_info:
        main([str(path)])

    captured = capsys.readouterr()
    assert exit_info.value.code == 0
    assert captured.err == "podman build output\n"
    assert captured.out == (
        "Assistant: Thinking... hmm 💭\n"
        "Assistant: hello\n"
        "→ Read: /x\n"
        "\n"
        "← Read ok\n"
        "    1 lines\n"
        "\n"
        "Result: success/False/done\n"
        "\n"
    )


def test_pretty_distinguishes_server_tool_blocks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    message = AssistantMessage(
        content=[ServerToolUseBlock(id="s1", name="web_search", input={})], model="m"
    )
    path = tmp_path / "run.jsonl"
    path.write_text(serialize_message(message, query="plan") + "\n")

    with pytest.raises(SystemExit):
        main([str(path)])

    out = capsys.readouterr().out
    assert out.startswith(
        "Assistant: ServerToolUseBlock(id='s1', name='web_search', input={})"
    )


def test_pretty_reports_records_that_do_not_match_the_sdk_types(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    record = json.loads(
        serialize_message(
            AssistantMessage(content=[TextBlock(text="hello")], model="m"), query="plan"
        )
    )
    record["message"]["content"][0]["new_upstream_field"] = 1
    raw = json.dumps(record)
    path = tmp_path / "run.jsonl"
    path.write_text(raw + "\n")

    with pytest.raises(SystemExit) as exit_info:
        main([str(path)])

    captured = capsys.readouterr()
    assert exit_info.value.code == 1
    assert captured.out == raw + "\n"
    assert "invalid record" in captured.err
    assert "new_upstream_field" in captured.err


def test_pretty_reports_truncated_records(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    raw = serialize_message(
        AssistantMessage(content=[TextBlock(text="hello")], model="m"), query="plan"
    )[:-10]
    path = tmp_path / "run.jsonl"
    path.write_text("podman build output\n" + raw + "\n")

    with pytest.raises(SystemExit) as exit_info:
        main([str(path)])

    captured = capsys.readouterr()
    assert exit_info.value.code == 1
    assert captured.out == raw + "\n"
    assert "podman build output\n" in captured.err
    assert "invalid record" in captured.err


def test_pretty_reports_unknown_record_types(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    raw = json.dumps({"query": "plan", "type": "BrandNewMessage", "message": {}})
    path = tmp_path / "run.jsonl"
    path.write_text(raw + "\n")

    with pytest.raises(SystemExit) as exit_info:
        main([str(path)])

    captured = capsys.readouterr()
    assert exit_info.value.code == 1
    assert captured.out == raw + "\n"
    assert "unknown record type 'BrandNewMessage'" in captured.err


def test_pretty_tallies_usage_once_per_message_id(capsys: pytest.CaptureFixture[str]):
    usage = {"cache_creation_input_tokens": 1500, "cache_read_input_tokens": 500}
    state = RenderState()
    for block in (TextBlock(text="a"), TextBlock(text="b")):
        render_message_pretty(
            AssistantMessage(content=[block], model="m", usage=usage, message_id="m1"),
            state,
        )

    out = capsys.readouterr().out
    assert out.count("Σ") == 1
    assert "Σ 1.5k cache-write · 500 cache-read (so far)" in out
