import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from claudecode.agent import run


@pytest.mark.parametrize("read_only", [False, True])
def test_agent_handles_malformed_arguments_and_enforces_read_only(tmp_path, read_only):
    target = tmp_path / "existing.txt"
    target.write_text("original", encoding="utf-8")
    calls = [
        {
            "id": "malformed",
            "type": "function",
            "function": {"name": "read_file", "arguments": "[]"},
        },
        {
            "id": "write",
            "type": "function",
            "function": {
                "name": "write_file",
                "arguments": json.dumps({"path": str(target), "content": "updated"}),
            },
        },
        {
            "id": "read",
            "type": "function",
            "function": {
                "name": "read_file",
                "arguments": json.dumps({"path": str(target)}),
            },
        },
    ]
    message = Mock()
    message.tool_calls = [
        SimpleNamespace(id=call["id"], function=SimpleNamespace(**call["function"]))
        for call in calls
    ]
    message.model_dump.return_value = {"role": "assistant", "tool_calls": calls}
    final_message = SimpleNamespace(tool_calls=None, content="Finished")
    received = []

    def complete(**request):
        received.append({**request, "messages": request["messages"].copy()})
        reply = message if len(received) == 1 else final_message
        return SimpleNamespace(choices=[SimpleNamespace(message=reply)])

    client = Mock()
    client.chat.completions.create.side_effect = complete

    assert run("Inspect the file", client, "test-model", read_only=read_only) == "Finished"
    advertised_tools = {schema["function"]["name"] for schema in received[0]["tools"]}
    assert ("write_file" in advertised_tools) is (not read_only)
    results = {
        entry["tool_call_id"]: entry["content"]
        for entry in received[1]["messages"]
        if entry["role"] == "tool"
    }
    assert results["malformed"] == "Error: tool arguments must be a JSON object."
    if read_only:
        assert results["write"] == "Error: file writes are disabled in read-only mode."
        expected = "original"
    else:
        assert results["write"].startswith("Successfully wrote")
        expected = "updated"
    assert results["read"] == expected
    assert target.read_text(encoding="utf-8") == expected
