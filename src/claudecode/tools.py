"""Tool definitions and implementations for the AI agent."""

from __future__ import annotations

import logging
import sys
from itertools import islice
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tool schemas (sent to the LLM)
# ---------------------------------------------------------------------------

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read and return the contents of a file at the given path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Absolute or relative path to the file.",
                    },
                    "start_line": {"type": "integer", "description": "First line, inclusive, starting at 1."},
                    "end_line": {"type": "integer", "description": "Last line, inclusive."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Write text content to a file, creating it (and any missing parent "
                "directories) if it does not exist, or overwriting it if it does."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path where the file should be written.",
                    },
                    "content": {
                        "type": "string",
                        "description": "Text content to write into the file.",
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": (
                "List the contents of a directory. Returns filenames and whether "
                "each entry is a file or directory."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to the directory to list. Defaults to the current working directory.",
                    }
                },
                "required": [],
            },
        },
    },
]


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def read_file(path: str, start_line: int = 1, end_line: int | None = None) -> str:
    if not 1 <= start_line <= sys.maxsize or (
        end_line is not None and not start_line <= end_line <= sys.maxsize
    ):
        return "Error: line numbers must be positive and end_line must be at least start_line."
    file = Path(path)
    if not file.exists():
        return f"Error: file not found: {path}"
    if not file.is_file():
        return f"Error: path is not a file: {path}"
    try:
        with file.open(encoding="utf-8-sig") as stream:
            content = "".join(islice(stream, start_line - 1, end_line))
        logger.debug("read_file: read %d chars from %s", len(content), path)
        return content
    except UnicodeDecodeError:
        return f"Error: file is not valid UTF-8 text: {path}"
    except OSError as exc:
        return f"Error reading file: {exc}"


def write_file(path: str, content: str) -> str:
    file = Path(path)
    try:
        content.encode("utf-8")  # Validate before opening an existing file for writing.
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        logger.debug("write_file: wrote %d chars to %s", len(content), path)
        return f"Successfully wrote {len(content)} characters to {path}"
    except UnicodeEncodeError:
        return f"Error: content cannot be encoded as UTF-8: {path}"
    except OSError as exc:
        return f"Error writing file: {exc}"


def list_dir(path: str = ".") -> str:
    directory = Path(path)
    if not directory.exists():
        return f"Error: directory not found: {path}"
    if not directory.is_dir():
        return f"Error: path is not a directory: {path}"
    try:
        entries = sorted(directory.iterdir(), key=lambda e: (e.is_file(), e.name))
        lines = []
        for entry in entries:
            kind = "file" if entry.is_file() else "dir"
            size = f"  {entry.stat().st_size}B" if entry.is_file() else ""
            lines.append(f"[{kind}]{size}  {entry.name}")
        result = "\n".join(lines) if lines else "(empty directory)"
        logger.debug("list_dir: listed %d entries in %s", len(entries), path)
        return result
    except OSError as exc:
        return f"Error listing directory: {exc}"


# ---------------------------------------------------------------------------
# Dispatcher — maps tool name → callable
# ---------------------------------------------------------------------------

_DISPATCH: dict[str, Any] = {
    "read_file": read_file,
    "write_file": write_file,
    "list_dir": list_dir,
}
_PARAMETERS = {
    schema["function"]["name"]: schema["function"]["parameters"]
    for schema in TOOL_SCHEMAS
}


def execute(name: str, arguments: Any) -> str:
    """Execute a tool by name and return its string result."""
    fn = _DISPATCH.get(name)
    if fn is None:
        return f"Error: unknown tool '{name}'"
    if not isinstance(arguments, dict):
        return "Error: tool arguments must be a JSON object."

    parameters = _PARAMETERS[name]
    properties = parameters["properties"]
    for key in parameters["required"]:
        if key not in arguments:
            return f"Error: missing required tool argument '{key}'."
    for key, value in arguments.items():
        if key not in properties:
            return f"Error: unexpected tool argument '{key}'."
        if properties[key]["type"] == "string" and not isinstance(value, str):
            return f"Error: tool argument '{key}' must be a string."
        if properties[key]["type"] == "integer" and type(value) is not int:
            return f"Error: tool argument '{key}' must be an integer."

    logger.info("Executing tool: %s", name)
    return fn(**arguments)
