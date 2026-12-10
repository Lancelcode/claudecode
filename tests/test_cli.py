import io
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from openai import OpenAI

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


def test_review_workflow_with_sdk_and_filesystem(monkeypatch, tmp_path, capsys):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    source = workspace / "example.py"
    source.write_text("first\nsecond\nthird\n", encoding="utf-8-sig")
    (workspace / "binary").write_bytes(b"\xff")
    (tmp_path / "review.md").write_text("Check compatibility", encoding="utf-8-sig")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(sys, "stdin", io.StringIO("diff --git a/example.py b/example.py\n"))
    monkeypatch.setattr(sys, "argv", [
        "claudecode", "--review-diff", "--prompt-file", "review.md",
        "-C", "repo", "--max-tool-rounds", "1", "--json", "--model", "test-model",
    ])

    def tool_call(name, call_id, **arguments):
        return {
            "type": "function", "id": call_id,
            "function": {"name": name, "arguments": json.dumps(arguments)},
        }

    payloads = []

    def respond(request):
        payload = json.loads(request.content)
        payloads.append(payload)
        message = {"role": "assistant", "content": "Review complete"}
        if len(payloads) == 1:
            message.update(content=None, tool_calls=[
                tool_call("read_file", "slice", path="example.py", start_line=1, end_line=2),
                tool_call("read_file", "binary", path="binary"),
                tool_call("write_file", "write", path="example.py", content="changed"),
            ])
        return httpx.Response(200, json={"choices": [{"index": 0, "message": message}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        with OpenAI(api_key="test-key", base_url="https://provider.example/v1", http_client=http) as client:
            monkeypatch.setattr(cli, "OpenAI", lambda **_: client)
            cli.main()

    assert len(payloads) == 2
    assert "Check compatibility" in payloads[0]["messages"][0]["content"]
    assert "diff --git" in payloads[0]["messages"][0]["content"]
    assert {tool["function"]["name"] for tool in payloads[0]["tools"]} == {"read_file", "list_dir"}
    results = {
        entry["tool_call_id"]: entry["content"]
        for entry in payloads[1]["messages"] if entry["role"] == "tool"
    }
    assert results == {
        "slice": "first\nsecond\n",
        "binary": "Error: file is not valid UTF-8 text: binary",
        "write": "Error: file writes are disabled in read-only mode.",
    }
    assert source.read_text(encoding="utf-8-sig") == "first\nsecond\nthird\n"
    assert Path.cwd() == tmp_path
    assert json.loads(capsys.readouterr().out) == {
        "model": "test-model", "response": "Review complete",
    }


@pytest.mark.parametrize("status", [200, 429])
def test_piped_prompt_without_tools_and_provider_errors(monkeypatch, capsys, status):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(sys, "stdin", io.StringIO("First line\nSecond line"))
    monkeypatch.setattr(sys, "argv", [
        "claudecode", "-p", "-", "--no-tools", "--json",
    ])

    def respond(request):
        payload = json.loads(request.content)
        assert payload["messages"] == [{"role": "user", "content": "First line\nSecond line"}]
        assert "tools" not in payload
        assert "tool_choice" not in payload
        if status == 429:
            return httpx.Response(status, json={"error": {"message": "provider details"}})
        return httpx.Response(200, json={"choices": [
            {"index": 0, "message": {"role": "assistant", "content": "Done"}}
        ]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        with OpenAI(api_key="test-key", http_client=http, max_retries=0) as client:
            monkeypatch.setattr(cli, "OpenAI", lambda **_: client)
            if status == 429:
                with pytest.raises(SystemExit, match="rate limit or quota"):
                    cli.main()
                assert capsys.readouterr().out == ""
            else:
                cli.main()
                assert json.loads(capsys.readouterr().out)["response"] == "Done"
