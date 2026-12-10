"""Agent loop, sends messages to the LLM, handles tool calls, and loops until done."""

from __future__ import annotations

import json
import logging
from typing import Any

from openai import OpenAI

from claudecode import tools

logger = logging.getLogger(__name__)

# Maximum number of tool-call rounds before we stop to avoid infinite loops.
MAX_ITERATIONS = 20


def run(
    prompt: str, client: OpenAI, model: str, *,
    read_only: bool = False, max_tool_rounds: int = MAX_ITERATIONS,
    use_tools: bool = True,
) -> str:
    """
    Run the agent loop for a given prompt.

    Sends the prompt to the model, executes any tool calls the model requests,
    feeds the results back, and repeats until the model returns a plain text
    response (no more tool calls) or we hit the tool-round limit.

    Returns the final text response.
    """
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    available_tools = [
        schema for schema in tools.TOOL_SCHEMAS
        if not read_only or schema["function"]["name"] != "write_file"
    ]
    tool_options = {"tools": available_tools, "tool_choice": "auto"} if use_tools else {}

    if max_tool_rounds < 1:
        raise ValueError("max_tool_rounds must be at least 1.")
    completion_count = max_tool_rounds + 1 if use_tools else 1
    for iteration in range(completion_count):
        logger.debug("Agent iteration %d — sending %d messages", iteration + 1, len(messages))

        response = client.chat.completions.create(
            model=model,
            messages=messages,
            **tool_options,
        )

        if not response.choices:
            raise RuntimeError("LLM returned an empty response.")

        message = response.choices[0].message
        if message.tool_calls and not use_tools:
            raise RuntimeError("The model requested a tool while tools were disabled.")

        # No tool calls → the model is done; return its text.
        if not message.tool_calls:
            logger.debug("Agent finished after %d iteration(s)", iteration + 1)
            return message.content or ""
        if iteration == max_tool_rounds:
            break

        # Append the assistant turn (with tool_calls) to the history.
        messages.append(message.model_dump(exclude_unset=True))

        # Execute every tool the model requested and collect results.
        for call in message.tool_calls:
            name = call.function.name
            try:
                arguments = json.loads(call.function.arguments)
            except json.JSONDecodeError as exc:
                result = f"Error: could not parse tool arguments: {exc}"
                logger.warning("Bad tool arguments for %s: %s", name, exc)
            else:
                if read_only and name == "write_file":
                    result = "Error: file writes are disabled in read-only mode."
                else:
                    result = tools.execute(name, arguments)

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": result,
                }
            )

    raise RuntimeError(
        f"Agent reached the limit of {max_tool_rounds} tool rounds without a final response."
    )
