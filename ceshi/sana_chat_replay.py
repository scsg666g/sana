#!/usr/bin/env python3
"""用 Python 复现 Sana 网页端对话请求。

脚本模拟在 sana.ai 网页端观察到的浏览器流程：
- 调用 /x-api/agent-v2/chat/{chat_id}/messages 发送 POST 请求
- 解析服务端返回的 SSE 流式响应

运行前可以把 SANA_COOKIE 设置为浏览器里已登录 Sana 的 Cookie 字符串。
不要提交或分享这个值。
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import random
import string
import sys
import urllib.error
import urllib.parse
import urllib.request
from json import JSONDecodeError
from typing import Any, Iterator


BASE_URL = "https://sana.ai"
DEFAULT_WORKSPACE_ID = "V4Tmyc6MTjbt"
DEFAULT_TIMEOUT = 60
STREAM_TIMEOUT = 120
ID_ALPHABET = string.ascii_letters + string.digits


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


def build_headers(
    *,
    workspace_id: str,
    cookie: str,
    referer: str,
    accept: str = "*/*",
    content_type: str | None = None,
) -> dict[str, str]:
    headers = {
        "Accept": accept,
        "Origin": BASE_URL,
        "Referer": referer,
        "sana-ai-workspace-id": workspace_id,
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
        ),
        "Cookie": cookie,
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def open_url(request: urllib.request.Request, *, timeout: int) -> urllib.response.addinfourl:
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise RuntimeError(f"Network error: {reason}") from exc


def request_json(url: str, *, cookie: str, workspace_id: str) -> Any:
    request = urllib.request.Request(
        url,
        method="GET",
        headers=build_headers(
            workspace_id=workspace_id,
            cookie=cookie,
            referer=f"{BASE_URL}/{workspace_id}/agent",
        ),
    )

    with open_url(request, timeout=DEFAULT_TIMEOUT) as response:
        raw_body = response.read().decode("utf-8", errors="replace")

    try:
        return json.loads(raw_body)
    except JSONDecodeError as exc:
        preview = raw_body[:300].replace("\n", "\\n")
        raise RuntimeError(f"Invalid JSON response: {preview}") from exc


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
) -> dict[str, Any]:
    payload: dict[str, Any] = {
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


def iter_sse_events(response: Any) -> Iterator[str]:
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
    debug_events: bool = False,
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
        headers=build_headers(
            workspace_id=workspace_id,
            cookie=cookie,
            referer=f"{BASE_URL}/{workspace_id}/agent/{chat_id}",
            accept="text/event-stream",
            content_type="application/json",
        ),
    )

    answer_parts: list[str] = []

    with open_url(request, timeout=STREAM_TIMEOUT) as response:
        for event_data in iter_sse_events(response):
            if event_data == "[DONE]":
                break

            try:
                event = json.loads(event_data)
            except JSONDecodeError:
                if debug_events:
                    print(f"[忽略非 JSON 事件] {event_data}", file=sys.stderr)
                continue

            event_type = event.get("type")
            if event_type == "text-delta":
                delta = event.get("delta", "")
                if delta:
                    print(delta, end="", flush=True)
                    answer_parts.append(delta)
            elif event_type == "data-sana-event":
                data = event.get("data") or {}
                if data.get("type") == "current-model":
                    payload = data.get("payload") or {}
                    active_model_id = payload.get("modelId")
                    if active_model_id:
                        print(f"[模型: {active_model_id}]", file=sys.stderr)
                elif debug_events:
                    print(f"[data-sana-event] {json.dumps(data, ensure_ascii=False)}", file=sys.stderr)
            elif event_type == "finish":
                print(file=sys.stdout)
                print(f"[结束原因: {event.get('finishReason')}]", file=sys.stderr)
            elif debug_events:
                print(f"[未知事件类型: {event_type}] {json.dumps(event, ensure_ascii=False)}", file=sys.stderr)

    return "".join(answer_parts)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="用 Python 向 Sana 会话发送消息。")
    parser.add_argument("prompt", nargs="?", metavar="消息内容", help="要发送的消息文本。")
    parser.add_argument("--workspace-id", default=DEFAULT_WORKSPACE_ID)
    parser.add_argument("--chat-id", default=None, help="已有会话 id；不传则创建新会话。")
    parser.add_argument("--cookie", default=os.environ.get("SANA_COOKIE"), help="已登录的 Cookie 请求头内容。")
    parser.add_argument("--no-web-search", action="store_true", help="关闭 Sana 网页搜索。")
    parser.add_argument("--model", default=None, help="作为 languageModel 发送的模型值。")
    parser.add_argument("--parent-message-id", default=None, help="继续会话时可选的父消息 id。")
    parser.add_argument("--intent", default=None, help="要发送的 intent.type，例如 create-doc、create-image。")
    parser.add_argument("--asset-id", action="append", default=[], help="附加一个资源 id，可重复使用。")
    parser.add_argument("--teamspace-id", action="append", default=[], help="附加一个 teamspace id，可重复使用。")
    parser.add_argument("--source-type-group", action="append", default=[], help="附加一个 sourceTypeGroup，可重复使用。")
    parser.add_argument("--list-models", action="store_true", help="列出可用模型后退出。")
    parser.add_argument("--list-chats", action="store_true", help="列出最近会话后退出。")
    parser.add_argument("--list-source-groups", action="store_true", help="列出可用来源分组后退出。")
    parser.add_argument("--list-teamspaces", action="store_true", help="列出可用 teamspace 后退出。")
    parser.add_argument("--chat-limit", type=int, default=15, help="配合 --list-chats 使用，指定列出的会话数量。")
    parser.add_argument("--debug-events", action="store_true", help="输出未识别的 SSE 事件，便于调试。")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if not args.cookie:
        args.cookie = getpass.getpass("请输入已登录的 Sana Cookie 请求头: ").strip()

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
        parser.error("除非使用列表类参数，否则必须提供消息内容。")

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
        debug_events=args.debug_events,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
