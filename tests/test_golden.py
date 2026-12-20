from pathlib import Path

import pytest
from syrupy.assertion import SnapshotAssertion

from claude_scripts.pretty import main

_FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    "fixture",
    [
        "plan-run.jsonl",
        "over-budget.jsonl",
        "exit-plan-mode-error.jsonl",
        "cli-stream-run.jsonl",
    ],
)
def test_golden_capture_parses_and_renders_unchanged(
    fixture: str, capsys: pytest.CaptureFixture[str], snapshot: SnapshotAssertion
):
    """A real `claude-plan` or `claude -p` capture must parse and render stably.

    A validation failure here means the SDK's types drifted from the JSONL
    contract. A snapshot mismatch means the renderer's output changed; if that
    is intended, regenerate the snapshot with `uv run pytest --snapshot-update`.
    """
    with pytest.raises(SystemExit) as exit_info:
        main([str(_FIXTURES / fixture)])

    captured = capsys.readouterr()
    assert captured.err == ""
    assert exit_info.value.code == 0
    assert captured.out == snapshot
