import dataclasses
from collections.abc import Iterable
from typing import assert_never

from claude_agent_sdk import (
    AssistantMessage,
    ContentBlock,
    ConversationResetMessage,
    HookEventMessage,
    RateLimitEvent,
    ResultMessage,
    ServerToolResultBlock,
    ServerToolUseBlock,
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

_INDENT = "  "
_THINKING_PREVIEW_CHARS = 80
_FALLBACK_RESULT_CHARS = 200


@dataclasses.dataclass(frozen=True)
class RenderConfig:
    """User-tunable rendering options."""

    max_bash_output_lines: int = 5
    max_file_results: int = 5


@dataclasses.dataclass
class RenderState:
    """What the renderer remembers between messages of one run."""

    config: RenderConfig = dataclasses.field(default_factory=RenderConfig)
    # tool_use_id -> the call, so results can name their tool.
    tool_uses: dict[str, ToolUseBlock] = dataclasses.field(default_factory=dict)
    # tool_use_id -> indent depth of the message that made the call, so
    # subagent messages (parent_tool_use_id) nest one level deeper.
    depths: dict[str, int] = dataclasses.field(default_factory=dict)
    # task_id -> description, so later task events can name their task.
    tasks: dict[str, str] = dataclasses.field(default_factory=dict)
    # Latest cumulative `thinking_tokens` estimate for the thought in flight.
    thinking_tokens: int = 0
    # message_ids already tallied: one API response is split into several
    # AssistantMessages (one per content block) that repeat the same usage.
    seen_message_ids: set[str] = dataclasses.field(default_factory=set)
    # Running input-side totals. Output tokens are deliberately not tracked:
    # per-message `output_tokens` is a streaming-start placeholder.
    input_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0


def render_fields(fields: Iterable[object]):
    return "/".join(str(f) for f in fields if f is not None and f != "")


def compact_value(value: object):
    if value is None or isinstance(value, (int, float, bool, range, complex)):
        return None
    if isinstance(value, str):
        max_len = 50
        if len(value) < max_len:
            return value
        return value[:max_len] + f"...({len(value)})"
    if isinstance(value, list):
        return [compact_value(v) for v in value]
    if isinstance(value, dict):
        return {k: compact_value(v) for k, v in value.items()}
    return f"[nocompact] {value!r}"


def _as_dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _as_str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _count_lines(text: str) -> int:
    return len(text.splitlines())


def _cap_lines(text: str, max_lines: int) -> list[str]:
    """Return `text`'s lines, keeping the first and last few if there are many."""
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return lines
    head = (max_lines + 1) // 2
    tail = max_lines // 2
    hidden = len(lines) - head - tail
    marker = f"... ({hidden} more lines, {len(lines)} total)"
    return [*lines[:head], marker, *(lines[-tail:] if tail else [])]


def _cap_items(items: list[str], max_items: int, noun: str) -> list[str]:
    if len(items) <= max_items:
        return items
    return [*items[:max_items], f"... ({len(items) - max_items} more {noun})"]


def _format_tokens(count: object) -> str:
    if not isinstance(count, int):
        return "? tokens"
    if count >= 1000:
        return f"{count / 1000:.1f}k tokens"
    return f"{count} tokens"


def _short_count(count: int) -> str:
    return f"{count / 1000:.1f}k" if count >= 1000 else str(count)


def _tally_usage(message: AssistantMessage, state: RenderState) -> str | None:
    """Add a new API turn's usage to the running totals; return the tally line."""
    usage = message.usage
    message_id = message.message_id
    if not usage or not message_id or message_id in state.seen_message_ids:
        return None
    state.seen_message_ids.add(message_id)
    state.input_tokens += usage.get("input_tokens") or 0
    state.cache_write_tokens += usage.get("cache_creation_input_tokens") or 0
    state.cache_read_tokens += usage.get("cache_read_input_tokens") or 0
    return (
        f"Σ {_short_count(state.cache_write_tokens)} cache-write · "
        f"{_short_count(state.cache_read_tokens)} cache-read (so far)"
    )


def _render_result_cost(message: ResultMessage) -> str | None:
    """Final authoritative totals; `usage` is last-turn only, so sum `model_usage`."""
    models = [m for m in (message.model_usage or {}).values() if isinstance(m, dict)]

    def total(key: str) -> int:
        return sum(m.get(key) or 0 for m in models)

    parts = []
    if message.total_cost_usd is not None:
        parts.append(f"${message.total_cost_usd:.2f}")
    if models:
        output = _short_count(total("outputTokens"))
        thinking = (
            (message.usage or {})
            .get("output_tokens_details", {})
            .get("thinking_tokens")
        )
        if isinstance(thinking, int):
            output += f" ({_short_count(thinking)} thinking, last turn)"
        parts += [
            f"{output} output",
            f"{_short_count(total('cacheCreationInputTokens'))} cache-write",
            f"{_short_count(total('cacheReadInputTokens'))} cache-read",
        ]
    return "Cost: " + " · ".join(parts) if parts else None


def _format_seconds(ms: object) -> str:
    if not isinstance(ms, (int, float)):
        return "?s"
    return f"{ms / 1000:.1f}s"


def _summarize_tool_use(name: str, tool_input: dict[str, object]) -> list[str]:
    match name:
        case "Bash":
            lines = [f"$ {_as_str(tool_input.get('command'))}"]
            if description := _as_str(tool_input.get("description")):
                lines.append(f"# {description}")
            return lines
        case "Read":
            path = _as_str(tool_input.get("file_path"))
            extras = [
                f"{key}={tool_input[key]}"
                for key in ("offset", "limit")
                if tool_input.get(key) is not None
            ]
            return [f"{path} ({', '.join(extras)})" if extras else path]
        case "Edit":
            return [_as_str(tool_input.get("file_path"))]
        case "Write":
            path = _as_str(tool_input.get("file_path"))
            written = _count_lines(_as_str(tool_input.get("content")))
            return [f"{path} ({written} lines)"]
        case "Grep" | "Glob":
            pattern = _as_str(tool_input.get("pattern"))
            path = _as_str(tool_input.get("path"))
            return [f"{pattern} in {path}" if path else pattern]
        case "Agent":
            description = _as_str(tool_input.get("description"))
            subagent_type = _as_str(tool_input.get("subagent_type"))
            return [
                f"{description} ({subagent_type})" if subagent_type else description
            ]
        case _:
            return [render_fields([compact_value(tool_input)])]


def _content_text(content: object) -> str:
    """Flatten a tool result's `content` (str, or a list of text blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [_as_str(_as_dict(c).get("text")) for c in content]
        return "\n".join(p for p in parts if p)
    return ""


def _summarize_tool_result(
    name: str | None, content: object, tool_use_result: object, config: RenderConfig
) -> list[str]:
    # Subagent results arrive without `tool_use_result`; fall back to `content`.
    result = _as_dict(tool_use_result)
    text = _content_text(content)
    match name:
        case "Bash":
            lines = _cap_lines(
                _as_str(result.get("stdout")) if "stdout" in result else text,
                config.max_bash_output_lines,
            )
            if stderr := _as_str(result.get("stderr")):
                lines.append("stderr:")
                lines.extend(_cap_lines(stderr, config.max_bash_output_lines))
            return lines
        case "Read":
            file = _as_dict(result.get("file"))
            count = file.get("numLines") or file.get("totalLines")
            if count is None:
                count = _count_lines(_as_str(file.get("content")) or text)
            return [f"{count} lines"]
        case "Edit" | "Write":
            return []
        case "Grep" | "Glob":
            filenames = result.get("filenames")
            if isinstance(filenames, list):
                names = [str(f) for f in filenames]
                return [
                    f"{len(names)} files",
                    *_cap_items(names, config.max_file_results, "files"),
                ]
            matches = (_as_str(result.get("content")) or text).splitlines()
            return [
                f"{len(matches)} lines",
                *_cap_items(matches, config.max_file_results, "lines"),
            ]
        case "Agent":
            body = _content_text(result.get("content")) or text
            stats = ", ".join(
                [
                    _format_seconds(result.get("totalDurationMs")),
                    _format_tokens(result.get("totalTokens")),
                ]
            )
            return [stats, *_cap_lines(body, config.max_bash_output_lines)]
        case _:
            if len(text) > _FALLBACK_RESULT_CHARS:
                text = text[:_FALLBACK_RESULT_CHARS] + f"...({len(text)})"
            return text.splitlines()


def _render_thinking(b: ThinkingBlock, state: RenderState) -> list[str]:
    tokens = state.thinking_tokens
    state.thinking_tokens = 0
    header = f"Thinking... ({tokens} tokens)" if tokens else "Thinking..."
    if b.thinking:
        return [f"{header} {b.thinking} 💭"]
    return [header]


def _render_content_block(
    b: ContentBlock,
    state: RenderState,
    depth: int,
    *,
    label: str,
    tool_use_result: object = None,
) -> list[str]:
    match b:
        case TextBlock(text):
            return [f"{label}: {text}"]
        case ThinkingBlock():
            return [f"{label}: {line}" for line in _render_thinking(b, state)]
        case ToolUseBlock(id=id, name=name, input=input):
            state.tool_uses[id] = b
            state.depths[id] = depth
            first, *rest = _summarize_tool_use(name, input) or [""]
            return [f"→ {name}: {first}", *(f"    {line}" for line in rest)]
        case ToolResultBlock():
            return _render_tool_result(b, tool_use_result, state)
        case ServerToolUseBlock():
            return [f"{label}: {b}"]
        case ServerToolResultBlock():
            return [f"{label}: {b}"]
    assert_never(b)


def _render_tool_result(
    b: ToolResultBlock, tool_use_result: object, state: RenderState
) -> list[str]:
    tool = state.tool_uses.get(b.tool_use_id)
    name = tool.name if tool else None
    label = name or b.tool_use_id
    status = "ERROR" if b.is_error else "ok"
    if b.is_error:
        body = _cap_lines(_content_text(b.content), state.config.max_bash_output_lines)
    else:
        body = _summarize_tool_result(name, b.content, tool_use_result, state.config)
    return [f"← {label} {status}", *(f"    {line}" for line in body)]


def _emit(lines: list[str], depth: int, *, blank_after: bool = False) -> None:
    prefix = _INDENT * depth
    for line in lines:
        for sub in line.split("\n"):
            print(prefix + sub if sub else sub)
    if blank_after:
        print()


def _render_system_message(message: SystemMessage, state: RenderState) -> None:
    data = message.data
    match message:
        case TaskStartedMessage(task_id=task_id, description=description):
            state.tasks[task_id] = description
            subagent_type = _as_str(data.get("subagent_type"))
            suffix = f" ({subagent_type})" if subagent_type else ""
            depth = _task_depth(state, message.tool_use_id)
            _emit([f"▶ {description}{suffix}"], depth)
        case TaskProgressMessage(description=description, usage=usage):
            depth = _task_depth(state, message.tool_use_id)
            stats = (
                f"{_format_tokens(usage.get('total_tokens'))}, "
                f"{usage.get('tool_uses', '?')} tools, "
                f"{_format_seconds(usage.get('duration_ms'))}"
            )
            _emit([f"⋯ {description} — {stats}"], depth)
        case TaskNotificationMessage(task_id=task_id, status=status, summary=summary):
            description = state.tasks.get(task_id, task_id)
            depth = _task_depth(state, message.tool_use_id)
            _emit([f"■ {description}: {status} — {summary}"], depth)
        case TaskUpdatedMessage(task_id=task_id, patch=patch):
            if error := patch.get("error"):
                description = state.tasks.get(task_id, task_id)
                _emit([f"■ {description}: error — {error}"], 0)
        case _:
            match message.subtype:
                case "init":
                    _emit(
                        [
                            "Session: "
                            + render_fields(
                                [
                                    data.get("model"),
                                    data.get("cwd"),
                                    data.get("permissionMode"),
                                    f"{len(data.get('tools') or [])} tools",
                                ]
                            )
                        ],
                        0,
                        blank_after=True,
                    )
                case "thinking_tokens":
                    tokens = data.get("estimated_tokens")
                    if isinstance(tokens, int):
                        state.thinking_tokens = tokens
                case "vcs_state_changed":
                    _emit([f"⎇ {_as_str(data.get('kind')) or 'vcs state changed'}"], 0)
                case "code_change_published":
                    action = _as_str(data.get("action"))
                    text = f"⎇ {action} {_as_str(data.get('url'))}"
                    _emit([text.strip()], 0, blank_after=True)
                case _:
                    _emit([str(message)], 0, blank_after=True)


def _task_depth(state: RenderState, tool_use_id: str | None) -> int:
    if tool_use_id is None or tool_use_id not in state.depths:
        return 0
    return state.depths[tool_use_id] + 1


def render_message_pretty(message: object, state: RenderState | None = None) -> None:
    state = state or RenderState()
    match message:
        case ResultMessage(
            subtype=subtype,
            is_error=is_error,
            stop_reason=stop_reason,
            result=result,
            structured_output=structured_output,
            errors=errors,
            api_error_status=api_error_status,
            terminal_reason=terminal_reason,
        ):
            fields = [
                subtype,
                is_error,
                stop_reason,
                result,
                structured_output,
                errors,
                api_error_status,
                terminal_reason,
            ]
            lines = ["Result: " + render_fields(fields)]
            if cost := _render_result_cost(message):
                lines.append(cost)
            _emit(lines, 0, blank_after=True)

        case AssistantMessage(
            content=content,
            parent_tool_use_id=parent_tool_use_id,
            error=error,
            stop_reason=stop_reason,
        ):
            depth = _task_depth(state, parent_tool_use_id)
            lines = [
                line
                for b in content
                for line in _render_content_block(b, state, depth, label="Assistant")
            ]
            notable_stop = stop_reason not in (None, "end_turn", "tool_use")
            if trailer := render_fields([error, stop_reason if notable_stop else None]):
                lines.append(trailer)
            if tally := _tally_usage(message, state):
                lines.append(tally)
            _emit(lines, depth, blank_after=depth == 0)

        case UserMessage(
            content=content,
            parent_tool_use_id=parent_tool_use_id,
            tool_use_result=tool_use_result,
        ):
            depth = _task_depth(state, parent_tool_use_id)
            # A subagent's opening message just echoes the Agent call's prompt.
            is_prompt_echo = parent_tool_use_id is not None and (
                isinstance(content, str)
                or all(isinstance(b, TextBlock) for b in content)
            )
            if is_prompt_echo:
                return
            if isinstance(content, str):
                lines = [f"User: {content}"]
            else:
                lines = [
                    line
                    for b in content
                    for line in _render_content_block(
                        b, state, depth, label="User", tool_use_result=tool_use_result
                    )
                ]
            _emit(lines, depth, blank_after=depth == 0)

        case SystemMessage():
            _render_system_message(message, state)

        case RateLimitEvent(rate_limit_info=info):
            fields = [info.status, info.rate_limit_type]
            _emit([f"Rate limit: {render_fields(fields)}"], 0)

        case HookEventMessage(subtype=subtype, hook_event_name=name):
            _emit([f"Hook: {render_fields([subtype, name])}"], 0)

        case ConversationResetMessage():
            _emit(["Conversation reset"], 0, blank_after=True)

        case _:
            _emit([str(message)], 0, blank_after=True)
