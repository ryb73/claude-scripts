import dataclasses
import json
from typing import Literal

from claude_agent_sdk import Message

QueryName = Literal["plan", "filename"]


def serialize_message(message: Message, *, query: QueryName) -> str:
    """Serialize an SDK message to a single line of JSON.

    The payload is nested under `message` so its fields can never collide with
    the envelope keys. `type` is the message's class name, which lets a reader
    decide how to interpret the payload. Values that aren't JSON-native fall
    back to their `repr`.
    """
    return json.dumps(
        {
            "query": query,
            "type": type(message).__name__,
            "message": dataclasses.asdict(message),
        },
        default=repr,
    )
