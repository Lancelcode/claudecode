import io
import sys
from unittest.mock import Mock

import pytest

from claudecode import cli


@pytest.fixture
def backend(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    client = Mock()
    run = Mock(return_value="Review complete")
    monkeypatch.setattr(cli, "OpenAI", client)
    monkeypatch.setattr(cli.agent, "run", run)
    return client, run


def test_review_diff_uses_stdin_and_forces_read_only(monkeypatch, capsys, backend):
    diff = "diff --git a/main.py b/main.py\n@@ -1 +1 @@\n-old\n+new\n"
    client, run = backend
    monkeypatch.setattr(
        sys, "argv", ["claudecode", "--review-diff", "-p", "Check compatibility"]
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(diff))

    cli.main()

    run.assert_called_once()
    arguments = run.call_args.kwargs
    assert arguments["read_only"] is True
    assert arguments["client"] is client.return_value
    assert "Check compatibility" in arguments["prompt"]
    assert arguments["prompt"].endswith(diff)
    assert capsys.readouterr().out == "Review complete\n"


def test_review_diff_without_custom_prompt_uses_default(monkeypatch, backend):
    _, run = backend
    monkeypatch.setattr(sys, "argv", ["claudecode", "--review-diff"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("diff input\n"))

    cli.main()

    assert run.call_args.kwargs["prompt"].startswith(cli.REVIEW_PROMPT)


def test_plain_prompt_preserves_write_access(monkeypatch, backend):
    _, run = backend
    monkeypatch.setattr(sys, "argv", ["claudecode", "-p", "Create a file"])

    cli.main()

    assert run.call_args.kwargs["prompt"] == "Create a file"
    assert run.call_args.kwargs["read_only"] is False


@pytest.mark.parametrize(
    ("arguments", "terminal", "error"),
    [
        (["--review-diff"], False, "standard input is empty"),
        (["--review-diff"], True, "expects a Git diff on standard input"),
        ([], False, "provide --prompt or --review-diff"),
    ],
)
def test_invalid_input_stops_before_client(
    monkeypatch, capsys, backend, arguments, terminal, error
):
    client, _ = backend
    stdin = Mock()
    stdin.isatty.return_value = terminal
    stdin.read.return_value = ""
    monkeypatch.setattr(sys, "argv", ["claudecode", *arguments])
    monkeypatch.setattr(sys, "stdin", stdin)

    with pytest.raises(SystemExit, match="2"):
        cli.main()

    assert error in capsys.readouterr().err
    client.assert_not_called()
    if terminal:
        stdin.read.assert_not_called()
