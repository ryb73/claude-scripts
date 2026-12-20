import dataclasses
import functools
from typing import Any, Literal

import claude_agent_sdk.types as sdk_types
from claude_agent_sdk._errors import MessageParseError
from claude_agent_sdk._internal.message_parser import parse_message
from pydantic import ConfigDict, TypeAdapter

_DATACLASSES: dict[str, type] = {
    name: cls
    for name, cls in vars(sdk_types).items()
    if isinstance(cls, type) and dataclasses.is_dataclass(cls)
}


@functools.cache
def _get_adapter(name: str) -> TypeAdapter[Any]:
    # Wrapping in `| None` is deliberate: pydantic refuses a `config` for a bare
    # dataclass, but applies it to nested ones when the root type is a union.
    return TypeAdapter(_DATACLASSES[name] | None, config=ConfigDict(extra="forbid"))


def _revive(value: object) -> object:
    """Rebuild SDK dataclasses from their `type`-tagged JSON form, bottom-up.

    The SDK declares fields like `content` as plain unions, so pydantic can't
    tell structurally identical classes apart (`ToolUseBlock` vs
    `ServerToolUseBlock`). Resolving each tag to its class ourselves, children
    first, leaves the parent's union nothing to guess at.
    """
    if isinstance(value, list):
        return [_revive(v) for v in value]
    if not isinstance(value, dict):
        return value
    tag = value.get("type")
    if isinstance(tag, str) and tag in _DATACLASSES:
        fields = {k: _revive(v) for k, v in value.items() if k != "type"}
        # The SDK types `tool_use_result` as a dict, but the CLI emits a plain
        # string for tool errors (e.g. a disabled tool). Validate without it,
        # then reattach so the renderer still sees the original value.
        raw_result = fields.get("tool_use_result")
        if tag == "UserMessage" and isinstance(raw_result, str):
            del fields["tool_use_result"]
            message = _get_adapter(tag).validate_python(fields)
            message.tool_use_result = raw_result  # type: ignore[union-attr,assignment]
            return message
        return _get_adapter(tag).validate_python(fields)
    return {k: _revive(v) for k, v in value.items()}


class RecordError(ValueError):
    """A record is structurally not a serialized SDK message."""


RecordFormat = Literal["envelope", "cli"]


def detect_format(record: object) -> RecordFormat:
    """Guess whether a record is a `claude-plan` envelope or raw CLI stream-json.

    Envelopes carry a `query` key and an SDK class name as `type`; CLI records
    have a lowercase `type` such as `assistant` or `rate_limit_event`.

    Anything that isn't recognizably CLI output is treated as an envelope, so
    the envelope parser reports the error for malformed input.
    """
    if not isinstance(record, dict):
        return "envelope"
    tag = record.get("type")
    is_envelope = "query" in record or tag in _DATACLASSES
    return "cli" if isinstance(tag, str) and not is_envelope else "envelope"


def parse_cli_record(record: object) -> object | None:
    """Parse a record from `claude -p --output-format stream-json` into an SDK object.

    Delegates to the SDK's own parser. Returns `None` for message types the
    SDK doesn't recognize (forward compatibility); the caller should skip them.
    Raises `RecordError` if the record is malformed.
    """
    if not isinstance(record, dict):
        msg = "record is not a JSON object"
        raise RecordError(msg)
    if "query" in record:
        msg = "record looks like a claude-plan envelope, not CLI output"
        raise RecordError(msg)
    try:
        return parse_message(record)
    except MessageParseError as e:
        msg = f"invalid CLI record: {e}"
        raise RecordError(msg) from e


def parse_record(record: object) -> object:
    """Validate a serialized JSONL record back into the SDK object it came from.

    Raises `ValueError` (`RecordError`, or pydantic's `ValidationError`) when
    the record doesn't match the SDK's current types: unknown class,
    unexpected or missing fields, or wrong value types.
    """
    if not isinstance(record, dict):
        msg = "record is not a JSON object"
        raise RecordError(msg)
    tag = record.get("type")
    if not isinstance(tag, str) or tag not in _DATACLASSES:
        msg = f"unknown record type {tag!r}"
        raise RecordError(msg)
    payload = record.get("message")
    if not isinstance(payload, dict):
        msg = "record has no `message` object"
        raise RecordError(msg)
    return _revive({**payload, "type": tag})
