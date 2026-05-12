#!/usr/bin/env python3
"""用 Python 复现 Sana 网页端对话请求。

脚本模拟在 sana.ai 观察到的浏览器流程：
向 /x-api/agent-v2/chat/{chat_id}/messages 发送 POST 请求，并解析 SSE 流式响应。

运行前可以把 SANA_COOKIE 设置为浏览器里的已登录 Cookie 字符串。
不要提交或分享这个值。
"""

from __future__ import annotations

import argparse
import json
import os
import random
import string
import sys
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


ID_ALPHABET = string.ascii_letters + string.digits
SCRIPT_DIR = Path(__file__).resolve().parent
ENV_FILE = SCRIPT_DIR / ".env"


def load_dotenv(path: Path) -> None:
    if not path.exists() or not path.is_file():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue

        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]

        os.environ.setdefault(key, value)


load_dotenv(ENV_FILE)
BASE_URL = os.environ.get("SANA_BASE_URL", "https://sana.ai").rstrip("/")
DEFAULT_WORKSPACE_ID = os.environ.get("SANA_WORKSPACE_ID", "V4Tmyc6MTjbt")


def nanoid(size: int = 12) -> str:
    return "".join(random.SystemRandom().choice(ID_ALPHABET) for _ in range(size))


def normalize_cookie(raw: str) -> str:
    cookie = raw.strip()
    if cookie.lower().startswith("cookie:"):
        cookie = cookie.split(":", 1)[1].strip()
    cookie = " ".join(cookie.split())
    if "=" not in cookie:
        cookie = f"sana-ai-session={cookie}"
    return cookie


def request_json(url: str, *, cookie: str, workspace_id: str) -> Any:
    request = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Accept": "*/*",
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/{workspace_id}/agent",
            "sana-ai-workspace-id": workspace_id,
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
            ),
            "Cookie": cookie,
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


def list_available_models(*, workspace_id: str, cookie: str) -> list[dict[str, Any]]:
    url = f"{BASE_URL}/x-api/trpc/assistant.listAvailableModels"
    payload = request_json(url, cookie=cookie, workspace_id=workspace_id)
    data = payload.get("result", {}).get("data", [])
    if not isinstance(data, list):
        return []
    return data


def list_recent_chats(*, workspace_id: str, cookie: str, limit: int) -> list[dict[str, Any]]:
    input_payload = {
        "assetSourceTypes": ["sana-ai:chat"],
        "orderBy": "modified_at_epoch_ms",
        "withRoles": ["owner"],
        "limit": limit,
        "excludeTaskChats": False,
        "direction": "forward",
    }
    query = urllib.parse.urlencode(
        {"input": json.dumps(input_payload, ensure_ascii=False, separators=(",", ":"))}
    )
    url = f"{BASE_URL}/x-api/trpc/asset.listRecent?{query}"
    payload = request_json(url, cookie=cookie, workspace_id=workspace_id)
    assets = payload.get("result", {}).get("data", {}).get("assets", [])
    if not isinstance(assets, list):
        return []
    return assets


def list_available_source_type_groups(*, workspace_id: str, cookie: str) -> dict[str, dict[str, Any]]:
    url = f"{BASE_URL}/x-api/trpc/agentV2.listAvailableSourceTypeGroupsWithMetadata?input={urllib.parse.quote('{}')}"
    payload = request_json(url, cookie=cookie, workspace_id=workspace_id)
    data = payload.get("result", {}).get("data", {})
    if not isinstance(data, dict):
        return {}
    return data


def list_available_teamspaces(*, workspace_id: str, cookie: str) -> list[dict[str, Any]]:
    url = f"{BASE_URL}/x-api/trpc/teamspaceProcedures.listAvailableTeamspacesSortedByJoined"
    payload = request_json(url, cookie=cookie, workspace_id=workspace_id)
    data = payload.get("result", {}).get("data", [])
    if not isinstance(data, list):
        return []
    return data


def build_payload(
    prompt: str,
    web_search: bool,
    model_id: str | None = None,
    parent_message_id: str | None = None,
    intent_type: str | None = None,
    asset_ids: list[str] | None = None,
    teamspace_ids: list[str] | None = None,
    source_type_groups: list[str] | None = None,
) -> dict:
    payload = {
        "version": 0,
        "assetIds": asset_ids or [],
        "teamspaceIds": teamspace_ids or [],
        "sourceTypeGroups": source_type_groups or [],
        "isWebSearchEnabled": web_search,
        "userMessage": {
            "parts": [{"type": "text", "text": prompt}],
            "id": f"msg-{nanoid()}",
            "role": "user",
        },
    }
    if model_id:
        payload["languageModel"] = model_id
    if parent_message_id:
        payload["parentMessageId"] = parent_message_id
    if intent_type:
        payload["intent"] = {"type": intent_type}
    return payload


def iter_sse_events(response):
    data_lines: list[str] = []

    for raw_line in response:
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")

        if not line:
            if data_lines:
                yield "\n".join(data_lines)
                data_lines.clear()
            continue

        if line.startswith("data:"):
            data_lines.append(line.removeprefix("data:").strip())

    if data_lines:
        yield "\n".join(data_lines)


def send_message(
    *,
    workspace_id: str,
    chat_id: str,
    cookie: str,
    prompt: str,
    web_search: bool,
    model_id: str | None = None,
    parent_message_id: str | None = None,
    intent_type: str | None = None,
    asset_ids: list[str] | None = None,
    teamspace_ids: list[str] | None = None,
    source_type_groups: list[str] | None = None,
) -> str:
    url = f"{BASE_URL}/x-api/agent-v2/chat/{chat_id}/messages"
    body = json.dumps(
        build_payload(
            prompt,
            web_search,
            model_id=model_id,
            parent_message_id=parent_message_id,
            intent_type=intent_type,
            asset_ids=asset_ids,
            teamspace_ids=teamspace_ids,
            source_type_groups=source_type_groups,
        ),
        ensure_ascii=False,
    ).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/{workspace_id}/agent/{chat_id}",
            "sana-ai-workspace-id": workspace_id,
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
            ),
            "Cookie": cookie,
        },
    )

    answer_parts: list[str] = []

    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            for event_data in iter_sse_events(response):
                if event_data == "[DONE]":
                    break

                try:
                    event = json.loads(event_data)
                except json.JSONDecodeError:
                    continue

                event_type = event.get("type")
                if event_type == "text-delta":
                    delta = event.get("delta", "")
                    print(delta, end="", flush=True)
                    answer_parts.append(delta)
                elif event_type == "data-sana-event":
                    data = event.get("data") or {}
                    if data.get("type") == "current-model":
                        payload = data.get("payload") or {}
                        model_id = payload.get("modelId")
                        if model_id:
                            print(f"[模型: {model_id}]", file=sys.stderr)
                elif event_type == "finish":
                    print(file=sys.stdout)
                    print(f"[结束原因: {event.get('finishReason')}]", file=sys.stderr)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc

    return "".join(answer_parts)


def main() -> int:
    parser = argparse.ArgumentParser(description="用 Python 向 Sana 会话发送消息。")
    parser.add_argument("prompt", nargs="?", metavar="消息内容", help="要发送的消息文本。")
    parser.add_argument("--workspace-id", default=DEFAULT_WORKSPACE_ID)
    parser.add_argument("--chat-id", default=None, help="已有会话 id。不传则创建新会话。")
    parser.add_argument("--cookie", default=os.environ.get("SANA_COOKIE"), help="已登录的 Cookie 请求头内容。")
    parser.add_argument("--no-web-search", action="store_true", help="关闭 Sana 网页搜索。")
    parser.add_argument("--model", default=None, help="要作为 languageModel 发送的模型值。")
    parser.add_argument("--parent-message-id", default=None, help="继续会话时可选的父消息 id。")
    parser.add_argument("--intent", default=None, help="要发送的 intent.type，例如 create-doc、create-image。")
    parser.add_argument("--asset-id", action="append", default=[], help="附加一个资产 id，可重复使用。")
    parser.add_argument("--teamspace-id", action="append", default=[], help="附加一个 teamspace id，可重复使用。")
    parser.add_argument("--source-type-group", action="append", default=[], help="附加一个 sourceTypeGroup，可重复使用。")
    parser.add_argument("--list-models", action="store_true", help="列出可用模型后退出。")
    parser.add_argument("--list-chats", action="store_true", help="列出最近会话后退出。")
    parser.add_argument("--list-source-groups", action="store_true", help="列出可用来源分组后退出。")
    parser.add_argument("--list-teamspaces", action="store_true", help="列出可用 teamspace 后退出。")
    parser.add_argument("--chat-limit", type=int, default=15, help="配合 --list-chats 使用，指定列出的会话数量。")
    args = parser.parse_args()

    if not args.cookie:
        args.cookie = input("请粘贴已登录的 Sana Cookie 请求头: ").strip()

    if not args.cookie:
        print("缺少 Cookie。", file=sys.stderr)
        return 2

    args.cookie = normalize_cookie(args.cookie)

    if args.list_models:
        models = list_available_models(workspace_id=args.workspace_id, cookie=args.cookie)
        for model in models:
            value = model.get("value") or model.get("modelName") or ""
            label = model.get("label") or value
            description = model.get("description") or ""
            print(f"{value}\t{label}\t{description}")
        return 0

    if args.list_source_groups:
        groups = list_available_source_type_groups(workspace_id=args.workspace_id, cookie=args.cookie)
        for key, meta in groups.items():
            display_name = meta.get("displayName") or key
            description = meta.get("description") or ""
            print(f"{key}\t{display_name}\t{description}")
        return 0

    if args.list_teamspaces:
        teamspaces = list_available_teamspaces(workspace_id=args.workspace_id, cookie=args.cookie)
        for teamspace in teamspaces:
            teamspace_id = teamspace.get("id") or ""
            name = teamspace.get("name") or "(未命名)"
            role = teamspace.get("role") or ""
            visibility = teamspace.get("visibility") or ""
            print(f"{teamspace_id}\t{name}\t角色={role}\t可见性={visibility}")
        return 0

    if args.list_chats:
        chats = list_recent_chats(workspace_id=args.workspace_id, cookie=args.cookie, limit=args.chat_limit)
        for chat in chats:
            chat_id = chat.get("id") or ""
            name = chat.get("name") or "(未命名)"
            modified_at = chat.get("modifiedAtEpochMs") or ""
            created_at = chat.get("createdAtEpochMs") or ""
            url = f"{BASE_URL}/{args.workspace_id}/agent/{chat_id}" if chat_id else ""
            print(f"{chat_id}\t{name}\t修改时间={modified_at}\t创建时间={created_at}\t{url}")
        return 0

    if not args.prompt:
        parser.error("除非使用列表类参数，否则必须提供消息内容")

    chat_id = args.chat_id or nanoid()
    print(f"会话链接={BASE_URL}/{args.workspace_id}/agent/{chat_id}", file=sys.stderr)
    if args.model:
        print(f"指定模型={args.model}", file=sys.stderr)

    send_message(
        workspace_id=args.workspace_id,
        chat_id=chat_id,
        cookie=args.cookie,
        prompt=args.prompt,
        web_search=not args.no_web_search,
        model_id=args.model,
        parent_message_id=args.parent_message_id,
        intent_type=args.intent,
        asset_ids=args.asset_id,
        teamspace_ids=args.teamspace_id,
        source_type_groups=args.source_type_group,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
