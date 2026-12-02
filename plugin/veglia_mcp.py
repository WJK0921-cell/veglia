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
import smtplib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.mime.text import MIMEText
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


def _push_email(text: str) -> str | None:
    """Plain SMTP send. Returns None if SMTP_HOST not set — skips silently.

    Common presets (all zero-install on the phone — any Android has an email app):
      QQ邮箱: SMTP_HOST=smtp.qq.com  SMTP_PORT=465  PASSWORD=QQ邮箱里拿的"授权码"
      163邮箱: SMTP_HOST=smtp.163.com  SMTP_PORT=465  PASSWORD=授权码
      Gmail: SMTP_HOST=smtp.gmail.com  SMTP_PORT=465  PASSWORD=Google App Password
      Outlook: SMTP_HOST=smtp.office365.com  SMTP_PORT=587  PASSWORD=登录密码
    """
    host = os.environ.get("SMTP_HOST")
    if not host:
        return None
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ.get("SMTP_USER") or os.environ.get("SMTP_FROM")
    pwd = os.environ.get("SMTP_PASSWORD")
    to = os.environ.get("SMTP_TO") or user
    sender = os.environ.get("SMTP_FROM_NAME", "AI")
    if not (user and pwd and to):
        return f"email 配置不完整: 需要 SMTP_USER / SMTP_PASSWORD / SMTP_TO"

    msg = MIMEText(text, "plain", "utf-8")
    msg["From"] = f"{sender} <{user}>"
    msg["To"] = to
    msg["Subject"] = f"AI: {text[:40]}"

    try:
        if port == 465:
            s = smtplib.SMTP_SSL(host, port, timeout=10)
        else:
            s = smtplib.SMTP(host, port, timeout=10)
            s.starttls()
        s.login(user, pwd)
        s.sendmail(user, [to], msg.as_string())
        s.quit()
        return f"✅ 邮件推送 → {to}: {text[:40]}..."
    except Exception as e:
        return f"email 发送失败: {e}"


def _urlopen(url: str, *, method: str = "GET", data: bytes | None = None,
             headers: dict | None = None, timeout: int = 10) -> str:
    """Thin wrapper over urllib.request. Raises on HTTP/network errors — callers catch."""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        # Server酱 / PushPlus sometimes return 4xx with a JSON body we still want.
        return e.read().decode("utf-8", errors="replace")


def _push_wechat(title: str, text: str) -> str | None:
    """WeChat push via PushPlus or Server酱. Returns None if neither configured."""
    if token := os.environ.get("PUSHPLUS_TOKEN"):
        # PushPlus: http://www.pushplus.plus/send?token=xxx&title=AI&content=msg
        url = (f"http://www.pushplus.plus/send?token={urllib.parse.quote(token)}"
               f"&title={urllib.parse.quote(title)}"
               f"&content={urllib.parse.quote(text)}")
        raw = _urlopen(url, timeout=10)
        try:
            j = json.loads(raw)
            if j.get("code") == 200:
                return f"✅ 微信推送 (PushPlus): {text[:40]}..."
            return f"PushPlus 拒绝: {j.get('msg', raw[:80])}"
        except Exception:
            return f"PushPlus 异常: {raw[:80]}"

    if key := os.environ.get("SERVERCHAN_KEY"):
        # Server酱 (Turbo): https://sctapi.ftqq.com/{key}.send?title=AI&desp=msg
        url = (f"https://sctapi.ftqq.com/{urllib.parse.quote(key)}.send"
               f"?title={urllib.parse.quote(title)}"
               f"&desp={urllib.parse.quote(text)}")
        raw = _urlopen(url, timeout=10)
        try:
            j = json.loads(raw)
            if j.get("code") == 0:
                return f"✅ 微信推送 (Server酱): {text[:40]}..."
            return f"Server酱 拒绝: {j.get('message', raw[:80])}"
        except Exception:
            return f"Server酱 异常: {raw[:80]}"
    return None


def _push_telegram(text: str) -> str | None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return None
    url = (f"https://api.telegram.org/bot{urllib.parse.quote(token)}"
           f"/sendMessage?chat_id={urllib.parse.quote(chat_id)}"
           f"&text={urllib.parse.quote(text)}")
    raw = _urlopen(url, timeout=10)
    try:
        j = json.loads(raw)
        if j.get("ok"):
            return f"✅ Telegram 推送: {text[:40]}..."
        return f"Telegram 拒绝: {j.get('description', raw[:80])}"
    except Exception:
        return f"Telegram 异常: {raw[:80]}"


def _push_veglia(text: str) -> str | None:
    base, token = config()
    if not token:
        return None
    body = json.dumps({"text": text}).encode("utf-8")
    url = f"{base}/phone/message-enqueue?token={token}"
    try:
        raw = _urlopen(url, method="POST", data=body,
                       headers={"Content-Type": "application/json"})
    except Exception:
        return None  # Veglia server not running → skip, try next channel
    if json.loads(raw).get("ok"):
        return f"✅ Veglia APP 通知: {text[:40]}..."
    return f"Veglia server replied: {raw[:80]}"


def tool_message(text: str) -> str:
    """Push a proactive text notification to the phone.

    Zero-install, zero-app, zero-server. First configured channel wins:
      SMTP_HOST + SMTP_USER + SMTP_PASSWORD → 邮件 (任何 Android 自带邮箱 APP 收)
      TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID → Telegram
      PUSHPLUS_TOKEN                        → 微信 PushPlus
      SERVERCHAN_KEY                        → 微信 Server酱
      VEGLIA_URL + VEGLIA_TOKEN             → Veglia APP 系统通知 (需要 Veglia)
    """
    if not text or not text.strip():
        return "message text is empty — say something first."
    text = text.strip()[:500]

    for result in [
        _push_email(text),
        _push_telegram(text),
        _push_wechat("AI", text),
        _push_veglia(text),
    ]:
        if result is not None:
            return result

    return (
        "message not sent — no push channel configured. Fastest options:\n"
        "  邮件 (任何 Android 自带邮箱 APP): 设 SMTP_HOST / SMTP_USER / SMTP_PASSWORD\n"
        "    QQ邮箱: smtp.qq.com  465  授权码\n"
        "    163邮箱: smtp.163.com  465  授权码\n"
        "  Telegram: 设 TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID\n"
        "  微信: 扫 https://www.pushplus.plus 拿 token 设 PUSHPLUS_TOKEN"
    )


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
