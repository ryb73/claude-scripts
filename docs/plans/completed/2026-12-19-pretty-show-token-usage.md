# Show running token usage in `claude-pretty`

## Context
In the over-budget fixture the pretty output gives no sense of spend until the final `Result:` line, which doesn't even include the $ figure. Findings from `tests/fixtures/over-budget.jsonl`:

- **No running $ exists anywhere in the stream.** The only dollar values are `total_cost_usd` ($1.038) and `model_usage[...].costUSD` on the final `ResultMessage`.
- **Per-turn token usage does exist** on every `AssistantMessage.usage` (input, cache_creation, cache_read, output). Subagent turns are included (`parent_tool_use_id` set).
  - One API response is split into several `AssistantMessage`s (one per content block) that share a `message_id` and repeat the same `usage`. Naive summing double-counts (~2x), so dedupe by `message_id`.
  - The input side is accurate: it gives 67.7k cache-write and 247k cache-read, against a final 69.3k and 289k. The rest is likely turns that were never emitted.
  - **`output_tokens` is unusable.** It is a streaming-start placeholder (1 to 16 per turn, 103 total, against 18,421 in the final result). Real output tokens, mostly thinking, only appear at the end.
- `task_progress.usage.total_tokens` is already rendered per subagent. It is a different counter and is not summed into the main tally.
- Because of the output-token gap and the lack of a pricing table in the data, estimating $ along the way would be wrong, so we show tokens, not dollars. The user chose this approach.

## Changes (`src/claude_scripts/rendering.py`)
1. **RenderState**: add `seen_message_ids: set[str]` and running totals `cache_write_tokens`, `cache_read_tokens` and `input_tokens`. Do not track `output_tokens`.
2. **AssistantMessage branch** (~line 358): if `message_id` is new, add its `usage` to the totals. Append a tally line after the message only when it counts a new `message_id`, so split blocks don't repeat it. This keeps output to one line per API turn.
   - Format, reusing `_format_tokens`: `Σ 67.7k cache-write · 247.2k cache-read (so far)`. Indent it like the message. Show it for subagent turns too, since the tally is global.
   - Verify that `AssistantMessage` exposes `message_id` and `usage` in the installed SDK version. The fixture has both.
3. **ResultMessage branch** (~line 331): add the final authoritative figures. Print `Cost: $1.04 · 18.4k output (4.3k thinking) · 69.3k cache-write · 289.5k cache-read` from `total_cost_usd`, `usage` and `model_usage`. This also shows the gap against the running tally. Handle `None` fields.

## Tests
- `tests/test_pretty.py`: duplicate `message_id`s count once, the tally increases monotonically, a missing `usage` is tolerated, and the Result cost line renders. Use `toMatchInlineSnapshot`-style inline snapshots, per the project convention.
- `tests/test_golden.py`: regenerate the snapshot with `uv run pytest --snapshot-update` and review the diff by eye.

## Verification
- `uv run pytest`
- `uv run claude-pretty tests/fixtures/over-budget.jsonl`: confirm one tally line per API turn, a final tally near the real totals, and a Result cost line showing $1.04.
