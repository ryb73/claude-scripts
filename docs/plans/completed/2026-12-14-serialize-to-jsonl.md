# Emit JSON lines instead of `repr` when `--pretty` is off

## Context
`claude-plan` currently prints `repr(message)` for every SDK message when `--pretty` is not set (`src/claude_scripts/plan.py:76-80`). That output isn't machine-readable. The goal is JSONL on stdout, with each line tagged by message type and by which query produced it (`plan` or `filename`). The user also plans to later split `--pretty` into a standalone utility that reads this JSONL and renders it, so the format needs to be a stable, self-describing contract.

## Library question
Recommendation: stdlib (`dataclasses.asdict` + `json.dumps(..., default=repr)`). SDK messages are plain `@dataclass`es, and nested `TypedDict`s are already plain dicts.

Merits of the alternatives for *this* job:
- **pydantic** (`TypeAdapter(...).dump_json(fallback=repr)`): handles stdlib dataclasses directly, and `fallback` matches the `repr` behavior we want. For serialization alone it does the same thing as the stdlib, with a heavier import and an extra dependency.
- **msgspec** (`msgspec.json.encode(msg, enc_hook=repr)`): also handles dataclasses natively and is much faster. Speed is irrelevant here, since output is a few hundred lines per run, bounded by API latency.
- **Where a library would earn its place:** the future pretty utility, if it should rebuild typed messages from JSONL (decode and validate) instead of reading plain dicts. Either library can do that. The tagged-union support in msgspec only works for its own `Struct` types, not stdlib dataclasses, so with pydantic or msgspec the reader would still dispatch on the envelope's `type` field. That field is in the format from day one, so adding a library later won't change the JSONL contract.

So the choice can be deferred without cost. If you'd rather have a library now for the sake of the reader, pydantic is my pick over msgspec because it can validate dataclass types without extra type definitions.

## Design
Line format (one JSON object per line, stdout):
```json
{"query": "plan", "type": "AssistantMessage", "message": {...asdict fields...}}
```
The payload is nested under `message` rather than spread into the envelope, so a message field named `type` or `query` can never collide with the envelope keys.

Non-JSON-native values fall back to `repr` via `default=repr` (agreed acceptable).

## Changes
1. **New `src/claude_scripts/serialization.py`**: `serialize_message(message: Message, *, query: str) -> str`. It builds the envelope with `type(message).__name__` and `dataclasses.asdict(message)`, then returns `json.dumps(..., default=repr)`. It uses a named export, JSDoc-style docstring, and inferred types. `query` is typed as `Literal["plan", "filename"]`.
2. **`src/claude_scripts/plan.py`**:
   - `_print_message(message, *, pretty, query)`: the non-pretty branch becomes `print(serialize_message(message, query=query))`. The pretty branch is unchanged.
   - `run_planning_query` passes `query="plan"`. `run_filename_query` passes `query="filename"`.
   - stderr forwarding (`_print_stderr`) is unchanged and stays plain text.
3. **Tests (`tests/test_plan.py` or a new `tests/test_serialization.py`)**: cover `AssistantMessage` (with a `TextBlock` and a `ToolUseBlock`), `ResultMessage`, and a message holding a non-serializable value (checks the `repr` fallback). Use inline snapshots for the output lines. Confirm every line parses with `json.loads`.
4. **README**: if it documents output, note that the default output is now JSONL and describe the envelope.

## Verification
- `uv run pytest` (new serialization tests plus existing tests).
- `uv run ruff check` and `uv run pyrefly check` (the project uses strict pyrefly).
- Manual: run `claude-plan --dangerous "<small prompt>" | jq -c '{query, type}'` and confirm that each line parses and that both `plan` and `filename` queries appear. Run with `--pretty` and confirm the output is unchanged.

## Out of scope
The standalone pretty-printer that consumes JSONL. This plan only fixes the contract it will read.
