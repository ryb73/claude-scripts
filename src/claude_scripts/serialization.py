import dataclasses
import json
from typing import Literal

from claude_agent_sdk import Message

QueryName = Literal["plan", "filename"]


def _to_jsonable(value: object) -> object:
    """Recursively convert dataclasses to dicts tagged with their class name.

    Unlike `dataclasses.asdict`, this preserves class identity (as `type`) on
    every nested dataclass, so readers can tell e.g. a `ToolUseBlock` from a
    `ServerToolUseBlock`.
    """
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {"type": type(value).__name__} | {
            field.name: _to_jsonable(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
    if isinstance(value, list):
        return [_to_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _to_jsonable(v) for k, v in value.items()}
    return value


def serialize_message(message: Message, *, query: QueryName) -> str:
    """Serialize an SDK message to a single line of JSON.

    The payload is nested under `message` so its fields can never collide with
    the envelope keys. `type` is the message's class name, which lets a reader
    decide how to interpret the payload; nested dataclasses (content blocks)
    carry their own `type` too. Values that aren't JSON-native fall back to
    their `repr`.
    """
    return json.dumps(
        {
            "query": query,
            "type": type(message).__name__,
            "message": _to_jsonable(message),
        },
        default=repr,
    )
