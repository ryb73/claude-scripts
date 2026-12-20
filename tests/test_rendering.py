import pytest
from claude_agent_sdk import (
    AssistantMessage,
    SystemMessage,
    TaskNotificationMessage,
    TaskProgressMessage,
    TaskStartedMessage,
    TaskUpdatedMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from claude_scripts.rendering import RenderConfig, RenderState, render_message_pretty


def _render(messages: list[object], config: RenderConfig | None = None) -> None:
    state = RenderState(config=config or RenderConfig())
    for message in messages:
        render_message_pretty(message, state)


def _call(tool_id: str, name: str, tool_input: dict[str, object]) -> AssistantMessage:
    return AssistantMessage(
        content=[ToolUseBlock(id=tool_id, name=name, input=tool_input)], model="m"
    )


def _result(
    tool_id: str,
    content: str,
    *,
    is_error: bool = False,
    tool_use_result: dict[str, object] | None = None,
    parent: str | None = None,
) -> UserMessage:
    return UserMessage(
        content=[
            ToolResultBlock(tool_use_id=tool_id, content=content, is_error=is_error)
        ],
        tool_use_result=tool_use_result,
        parent_tool_use_id=parent,
    )


def test_bash_call_shows_full_command_and_description_and_result_is_capped(
    capsys: pytest.CaptureFixture[str],
):
    command = "echo " + "x" * 80
    _render(
        [
            _call("t1", "Bash", {"command": command, "description": "Say x"}),
            _result(
                "t1",
                "",
                tool_use_result={
                    "stdout": "\n".join(f"line{i}" for i in range(1, 9)),
                    "stderr": "oops",
                },
            ),
        ]
    )

    assert capsys.readouterr().out == (
        f"→ Bash: $ {command}\n"
        "    # Say x\n"
        "\n"
        "← Bash ok\n"
        "    line1\n"
        "    line2\n"
        "    line3\n"
        "    ... (3 more lines, 8 total)\n"
        "    line7\n"
        "    line8\n"
        "    stderr:\n"
        "    oops\n"
        "\n"
    )


def test_bash_output_cap_is_configurable(capsys: pytest.CaptureFixture[str]):
    _render(
        [_call("t1", "Bash", {"command": "c"}), _result("t1", "a\nb\nc\nd")],
        RenderConfig(max_bash_output_lines=10),
    )

    assert "    d\n" in capsys.readouterr().out


def test_write_call_shows_line_count_and_errors_are_marked(
    capsys: pytest.CaptureFixture[str],
):
    _render(
        [
            _call("t1", "Write", {"file_path": "/a.py", "content": "x\ny\nz\n"}),
            _result("t1", "permission denied", is_error=True),
        ]
    )

    assert capsys.readouterr().out == (
        "→ Write: /a.py (3 lines)\n\n← Write ERROR\n    permission denied\n\n"
    )


def test_grep_results_are_capped_and_configurable(capsys: pytest.CaptureFixture[str]):
    _render(
        [
            _call("t1", "Glob", {"pattern": "*.py", "path": "src"}),
            _result(
                "t1", "", tool_use_result={"filenames": [f"f{i}.py" for i in range(4)]}
            ),
        ],
        RenderConfig(max_file_results=2),
    )

    assert capsys.readouterr().out == (
        "→ Glob: *.py in src\n"
        "\n"
        "← Glob ok\n"
        "    4 files\n"
        "    f0.py\n"
        "    f1.py\n"
        "    ... (2 more files)\n"
        "\n"
    )


def test_subagent_messages_are_nested_under_the_agent_call(
    capsys: pytest.CaptureFixture[str],
):
    _render(
        [
            _call(
                "a1", "Agent", {"description": "Explore", "subagent_type": "Explore"}
            ),
            TaskStartedMessage(
                subtype="task_started",
                data={"subagent_type": "Explore"},
                task_id="k1",
                description="Explore",
                uuid="u",
                session_id="s",
                tool_use_id="a1",
                task_type="local_agent",
            ),
            UserMessage(content="the prompt", parent_tool_use_id="a1"),
            AssistantMessage(
                content=[TextBlock(text="hi")], model="m", parent_tool_use_id="a1"
            ),
            TaskProgressMessage(
                subtype="task_progress",
                data={},
                task_id="k1",
                description="Reading",
                usage={"total_tokens": 12400, "tool_uses": 3, "duration_ms": 2500},
                uuid="u",
                session_id="s",
                tool_use_id="a1",
                last_tool_name="Read",
            ),
            TaskNotificationMessage(
                subtype="task_notification",
                data={},
                task_id="k1",
                status="completed",
                output_file="/o",
                summary="done",
                uuid="u",
                session_id="s",
                tool_use_id="a1",
                usage=None,
            ),
        ]
    )

    assert capsys.readouterr().out == (
        "→ Agent: Explore (Explore)\n"
        "\n"
        "  ▶ Explore (Explore)\n"
        "  Assistant: hi\n"
        "  ⋯ Reading — 12.4k tokens, 3 tools, 2.5s\n"
        "  ■ Explore: completed — done\n"
    )


def test_thinking_shows_token_count_and_text(capsys: pytest.CaptureFixture[str]):
    tick = SystemMessage(subtype="thinking_tokens", data={"estimated_tokens": 588})
    thought = AssistantMessage(
        content=[ThinkingBlock(thinking="hmm", signature="s")], model="m"
    )
    _render([tick, thought])

    assert capsys.readouterr().out == ("Assistant: Thinking... (588 tokens) hmm 💭\n\n")


def test_system_messages_collapse_or_fall_back(capsys: pytest.CaptureFixture[str]):
    _render(
        [
            SystemMessage(
                subtype="init",
                data={
                    "model": "m",
                    "cwd": "/w",
                    "permissionMode": "plan",
                    "tools": ["a", "b"],
                },
            ),
            TaskUpdatedMessage(
                subtype="task_updated",
                data={},
                task_id="k1",
                patch={"status": "running"},
                status="running",
                session_id="s",
                uuid="u",
            ),
            SystemMessage(subtype="brand_new", data={"x": 1}),
        ]
    )

    assert capsys.readouterr().out == (
        "Session: m//w/plan/2 tools\n"
        "\n"
        "SystemMessage(subtype='brand_new', data={'x': 1})\n"
        "\n"
    )
