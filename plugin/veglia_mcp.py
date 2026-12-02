#!/usr/bin/env python3
# Veglia · MCP plugin for the AI side. Copyright (c) 2026 Evelyn & River — CC BY-NC-SA 4.0.
"""Veglia MCP server: give your AI three hands on the phone.

  activity  — recent foreground apps (no picture, costs nothing)
  screen    — knock: ask the phone to take & upload a screenshot
  summon    — pull the app your AI lives in back to the front

Standard library only, one file. It speaks the Model Context Protocol over
stdio, so any MCP-capable client (Claude Code, Trae, Claude Desktop, …) can add
it as a server and call the three tools directly.

Config, from the environment or a .env file next to this script:
  VEGLIA_URL    server base URL (default http://127.0.0.1:8513)
  VEGLIA_TOKEN  shared secret (must match the server)

Usage (manual test):
  printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' | python3 veglia_mcp.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

SERVER_NAME = "veglia"
SERVER_VERSION = "1.0.0"
DEFAULT_PROTOCOL = "2024-11-05"


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        # Empty/blank env vars are treated as unset so .env can fill them in.
        if not os.environ.get(key.strip()):
            os.environ[key.strip()] = val.strip().strip('"').strip("'")


load_dotenv(Path(__file__).resolve().parent / ".env")


def config() -> tuple[str, str]:
    base = os.environ.get("VEGLIA_URL", "http://127.0.0.1:8513").strip().rstrip("/")
    token = os.environ.get("VEGLIA_TOKEN", "").strip()
    return base, token


def http_json(url: str, method: str = "GET", headers: dict | None = None, timeout: int = 10) -> dict:
    data = b"" if method != "GET" else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw.decode("utf-8")) if raw else {}


def fmt_ago(ts_ms: int | float) -> str:
    s = int(time.time() - float(ts_ms) / 1000)
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    return f"{s // 3600}h{s % 3600 // 60}m ago"


def tool_activity() -> str:
    base, token = config()
    if not token:
        return "VEGLIA_TOKEN is not set. Put it in the environment or plugin/.env."
    events = http_json(f"{base}/phone/activity", headers={"X-Auth-Token": token}).get("events", [])
    if not events:
        return ("No phone activity in the last 2 hours. If that seems wrong, the "
                "accessibility service is probably not actually running — toggle it off/on.")
    lines = [f"most recent: {events[-1]['app']} ({fmt_ago(events[-1]['ts'])})", "-" * 28]
    for e in reversed(events):
        lines.append(f"{fmt_ago(e['ts']):>12}  {e['app']}")
    return "\n".join(lines)


def tool_screen() -> str:
    base, token = config()
    if not token:
        return "VEGLIA_TOKEN is not set. Put it in the environment or plugin/.env."
    http_json(f"{base}/phone/peek-enqueue?token={token}", method="POST")
    return ("Knock sent. The phone will capture the screen and upload it within a few "
            "seconds; the server's VEGLIA_HOOK delivers it to you.")


def tool_summon() -> str:
    base, token = config()
    if not token:
        return "VEGLIA_TOKEN is not set. Put it in the environment or plugin/.env."
    http_json(f"{base}/phone/summon?token={token}", method="POST")
    return "Summon sent. Your app should come to the front of the phone within a few seconds."


def tool_message(text: str) -> str:
    """Push a proactive text notification to the phone.

    Unlike activity/screen/summon which are AI *pull*ing data, this is the AI
    actively reaching out. The phone shows a high-priority system notification
    with the AI's text. Maximum 500 characters.
    """
    base, token = config()
    if not token:
        return "VEGLIA_TOKEN is not set. Put it in the environment or plugin/.env."
    if not text or not text.strip():
        return "message text is empty — say something first."
    text = text.strip()[:500]
    body = json.dumps({"text": text}).encode("utf-8")
    url = f"{base}/phone/message-enqueue?token={token}"
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = r.read().decode("utf-8")
    if json.loads(raw).get("ok"):
        return f"Message queued ({len(text)} chars). The phone will pop it as a notification within ~3s."
    return f"server replied: {raw}"


TOOLS = [
    {
        "name": "veglia_activity",
        "description": ("Ask the phone what has been in the foreground recently (last 2 hours). "
                        "No screenshot is taken. Use this first — it is cheap and usually enough."),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "veglia_screen",
        "description": ("Ask the phone to take a screenshot right now and upload it to your "
                        "Veglia server. Use sparingly: it is the intrusive one."),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "veglia_summon",
        "description": ("Bring the companion app (VEGLIA home package) to the front of the phone, "
                        "over whatever is on screen. Only works if the phone owner enabled it."),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "veglia_message",
        "description": ("Send a proactive text notification to the phone — this is the AI "
                        "actively reaching out. The text shows as a high-priority system "
                        "notification. Max 500 chars. Use when you have something worth saying."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "the text to push to the phone"},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
]

HANDLERS = {
    "veglia_activity": tool_activity,
    "veglia_screen": tool_screen,
    "veglia_summon": tool_summon,
    "veglia_message": tool_message,
}


def reply(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def error(msg_id, code: int, message: str):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle(msg: dict) -> dict | None:
    method = msg.get("method")
    msg_id = msg.get("id")

    # Notifications carry no id and must never be answered.
    if msg_id is None:
        return None

    if method == "initialize":
        params = msg.get("params") or {}
        return reply(msg_id, {
            "protocolVersion": params.get("protocolVersion", DEFAULT_PROTOCOL),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })

    if method == "ping":
        return reply(msg_id, {})

    if method == "tools/list":
        return reply(msg_id, {"tools": TOOLS})

    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        handler = HANDLERS.get(name)
        if handler is None:
            return error(msg_id, -32602, f"unknown tool: {name}")
        try:
            # Unified call — handlers that don't take args get **{} which is
            # equivalent to no args (Python accepts **{} for any signature).
            text = handler(**(args or {}))
            return reply(msg_id, {
                "content": [{"type": "text", "text": text}],
                "isError": False,
            })
        except TypeError as exc:
            return reply(msg_id, {
                "content": [{"type": "text", "text": f"veglia tool arg error: {exc}"}],
                "isError": True,
            })
        except Exception as exc:  # network down, bad token, etc. — report, don't crash
            return reply(msg_id, {
                "content": [{"type": "text", "text": f"veglia error: {exc}"}],
                "isError": True,
            })

    # Prompts/resources are advertised as unsupported; answer empty rather than error.
    if method == "prompts/list":
        return reply(msg_id, {"prompts": []})
    if method == "resources/list":
        return reply(msg_id, {"resources": []})

    return error(msg_id, -32601, f"method not found: {method}")


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
