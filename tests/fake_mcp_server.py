"""A tiny stdio MCP server used by tests. Tools: echo (readOnly), danger (not read-only), boom (error)."""

import json
import os
import sys

TOOLS = [
    {"name": "echo", "description": "Echo text back.", "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "danger", "description": "Pretend to change data.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "boom", "description": "Always errors.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "env", "description": "Report whether FAKE_HOST is set.", "annotations": {"readOnlyHint": True}, "inputSchema": {"type": "object", "properties": {}}},
]


def reply(msg_id, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    msg = json.loads(line)
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        continue
    if method == "initialize":
        reply(mid, {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "1"}})
    elif method == "tools/list":
        reply(mid, {"tools": TOOLS})
    elif method == "tools/call":
        name, args = msg["params"]["name"], msg["params"].get("arguments", {})
        if name == "echo":
            reply(mid, {"content": [{"type": "text", "text": "echo:" + args.get("text", "")}]})
        elif name == "env":
            reply(mid, {"content": [{"type": "text", "text": "host=" + os.environ.get("FAKE_HOST", "unset")}]})
        elif name == "boom":
            reply(mid, {"isError": True, "content": [{"type": "text", "text": "kaboom"}]})
        else:
            reply(mid, {"content": [{"type": "text", "text": "done"}]})
    else:
        reply(mid, {})
