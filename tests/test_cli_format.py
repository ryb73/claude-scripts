import json
from pathlib import Path

import pytest

from claude_scripts.parsing import RecordError, detect_format, parse_cli_record
from claude_scripts.pretty import main

_ASSISTANT = {
    "type": "assistant",
    "message": {
        "role": "assistant",
        "model": "m",
        "content": [{"type": "text", "text": "hello from the cli"}],
    },
}
_RESULT = {
    "type": "result",
    "subtype": "success",
    "duration_ms": 1,
    "duration_api_ms": 1,
    "is_error": False,
    "num_turns": 1,
    "session_id": "s",
    "result": "done",
}
_ENVELOPE = {
    "query": "plan",
    "type": "AssistantMessage",
    "message": {
        "type": "AssistantMessage",
        "content": [{"type": "TextBlock", "text": "hello from the envelope"}],
        "model": "m",
    },
}


def _write(tmp_path: Path, *records: object) -> str:
    path = tmp_path / "run.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    return str(path)


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit) as exit_info:
        main(argv)
    captured = capsys.readouterr()
    return exit_info.value.code, captured.out, captured.err


def test_detect_format_distinguishes_envelope_from_cli():
    assert detect_format(_ASSISTANT) == "cli"
    assert detect_format(_ENVELOPE) == "envelope"
    assert detect_format({"type": "rate_limit_event"}) == "cli"
    assert detect_format(["nope"]) == "envelope"


def test_parse_cli_record_wraps_sdk_errors_and_skips_unknown_types():
    with pytest.raises(RecordError):
        parse_cli_record({"type": "assistant"})
    with pytest.raises(RecordError):
        parse_cli_record("nope")
    assert parse_cli_record({"type": "some_future_type"}) is None


def test_pretty_auto_renders_cli_and_envelope_records_in_one_stream(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    code, out, err = _run([_write(tmp_path, _ASSISTANT, _ENVELOPE, _RESULT)], capsys)
    assert code == 0
    assert err == ""
    assert "hello from the cli" in out
    assert "hello from the envelope" in out


def test_pretty_skips_unknown_cli_record_types(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    code, out, err = _run([_write(tmp_path, {"type": "some_future_type"})], capsys)
    assert (code, out, err) == (0, "", "")


def test_pretty_renders_cli_event_summaries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    rate_limit = {
        "type": "rate_limit_event",
        "rate_limit_info": {"status": "allowed", "rateLimitType": "five_hour"},
        "uuid": "u",
        "session_id": "s",
    }
    code, out, err = _run([_write(tmp_path, rate_limit)], capsys)
    assert (code, out, err) == (0, "Rate limit: allowed/five_hour\n", "")


def test_pretty_fails_gracefully_on_malformed_cli_record(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    code, out, err = _run([_write(tmp_path, {"type": "assistant"})], capsys)
    assert code == 1
    assert json.loads(out) == {"type": "assistant"}
    assert "invalid CLI record" in err
