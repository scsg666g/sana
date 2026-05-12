#!/usr/bin/env python3
"""Sana 连续对话命令行客户端。

普通输入会直接发送给当前会话。
输入 / 可以打开指令菜单；输入 /help 查看全部指令。
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import Completer, Completion
    from prompt_toolkit.styles import Style
except ImportError:  # pragma: no cover - 仅用于无 prompt_toolkit 环境的降级
    PromptSession = None
    Completer = object
    Completion = None
    Style = None

from sana_chat_replay import (
    BASE_URL,
    DEFAULT_WORKSPACE_ID,
    build_payload,
    iter_sse_events,
    list_available_models,
    list_available_source_type_groups,
    list_available_teamspaces,
    list_recent_chats,
    nanoid,
    normalize_cookie,
    request_json,
)


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
)


@dataclass
class ChatState:
    workspace_id: str
    cookie: str
    chat_id: str = field(default_factory=nanoid)
    parent_message_id: str | None = None
    model_id: str | None = None
    intent_type: str | None = None
    web_search: bool = True
    asset_ids: list[str] = field(default_factory=list)
    teamspace_ids: list[str] = field(default_factory=list)
    source_type_groups: list[str] = field(default_factory=list)

    @property
    def chat_url(self) -> str:
        return f"{BASE_URL}/{self.workspace_id}/agent/{self.chat_id}"


@dataclass
class ChatResult:
    answer: str
    assistant_message_id: str | None
    model_id: str | None
    finish_reason: str | None


def send_message(state: ChatState, prompt: str) -> ChatResult:
    url = f"{BASE_URL}/x-api/agent-v2/chat/{state.chat_id}/messages"
    body = json.dumps(
        build_payload(
            prompt,
            state.web_search,
            model_id=state.model_id,
            parent_message_id=state.parent_message_id,
            intent_type=state.intent_type,
            asset_ids=state.asset_ids,
            teamspace_ids=state.teamspace_ids,
            source_type_groups=state.source_type_groups,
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
            "Referer": state.chat_url,
            "sana-ai-workspace-id": state.workspace_id,
            "User-Agent": USER_AGENT,
            "Cookie": state.cookie,
        },
    )

    answer_parts: list[str] = []
    assistant_message_id: str | None = None
    used_model_id: str | None = None
    finish_reason: str | None = None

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
                if event_type == "start":
                    assistant_message_id = event.get("messageId")
                elif event_type == "text-delta":
                    delta = event.get("delta", "")
                    print(delta, end="", flush=True)
                    answer_parts.append(delta)
                elif event_type == "data-sana-event":
                    data = event.get("data") or {}
                    if data.get("type") == "current-model":
                        payload = data.get("payload") or {}
                        used_model_id = payload.get("modelId")
                        if used_model_id:
                            print(f"[模型: {used_model_id}]", file=sys.stderr)
                elif event_type == "finish":
                    finish_reason = event.get("finishReason")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc

    if answer_parts:
        print()
    if finish_reason:
        print(f"[结束原因: {finish_reason}]", file=sys.stderr)

    return ChatResult(
        answer="".join(answer_parts),
        assistant_message_id=assistant_message_id,
        model_id=used_model_id,
        finish_reason=finish_reason,
    )


def load_latest_parent_message_id(state: ChatState) -> str | None:
    input_payload = {"chatId": state.chat_id}
    query = urllib.parse.urlencode(
        {"input": json.dumps(input_payload, ensure_ascii=False, separators=(",", ":"))}
    )
    url = f"{BASE_URL}/x-api/trpc/agentV2.getExistingMessages?{query}"
    payload = request_json(url, cookie=state.cookie, workspace_id=state.workspace_id)
    messages = payload.get("result", {}).get("data", {}).get("messages", [])
    if not isinstance(messages, list):
        return None

    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "assistant" and message.get("id"):
            return str(message["id"])
    return None


def print_help() -> None:
    print(
        """
可用指令：
  /                 打开可选择的指令菜单
  /help             显示帮助
  /status           显示当前会话状态
  /new [chat_id]    新建会话；可指定 chat_id
  /chat <chat_id>   切换到已有会话，并清空父消息
  /load-parent      从当前会话历史中加载最后一条助手消息 id
  /parent <id|clear> 设置或清空 parentMessageId
  /chats [数量]     列出最近会话
  /models           列出可用模型
  /model [值|clear] 设置、查看或清空模型
  /create [none|doc|image] 设置 Create 模式
  /sources          列出可用 Sources 来源分组
  /source <add|remove|set|clear> [值...] 管理 sourceTypeGroups
  /teamspaces       列出可用 teamspace
  /teamspace <add|remove|set|clear> [值...] 管理 teamspaceIds
  /asset <add|remove|set|clear> [值...] 管理 assetIds
  /web [on|off]     开启或关闭 Search web
  /exit             退出
""".strip()
    )


MENU_ITEMS = [
    ("/help", "显示帮助"),
    ("/status", "显示当前状态"),
    ("/new", "新建会话"),
    ("/chats", "列出最近会话"),
    ("/load-parent", "加载当前会话最后一条助手消息"),
    ("/models", "列出可用模型"),
    ("/model", "设置模型"),
    ("/create", "设置 Create 模式"),
    ("/sources", "列出 Sources 来源分组"),
    ("/source", "管理 sourceTypeGroups"),
    ("/teamspaces", "列出 teamspace"),
    ("/teamspace", "管理 teamspaceIds"),
    ("/web", "开启或关闭 Search web"),
    ("/exit", "退出"),
]

COMMAND_DESCRIPTIONS = {
    "/": "打开可选择的指令菜单",
    "/help": "显示帮助",
    "/status": "显示当前会话状态",
    "/new": "新建会话，可带 chat_id",
    "/chat": "切换到已有会话",
    "/load-parent": "加载当前会话最后一条助手消息",
    "/parent": "设置或清空 parentMessageId",
    "/chats": "列出最近会话",
    "/models": "列出可用模型",
    "/model": "设置、查看或清空模型",
    "/create": "设置 Create 模式",
    "/sources": "列出可用 Sources 来源分组",
    "/source": "管理 sourceTypeGroups",
    "/teamspaces": "列出可用 teamspace",
    "/teamspace": "管理 teamspaceIds",
    "/asset": "管理 assetIds",
    "/web": "开启或关闭 Search web",
    "/exit": "退出",
}

ARG_COMPLETIONS = {
    "/create": [("none", "默认模式"), ("doc", "Create -> Doc"), ("image", "Create -> Image")],
    "/web": [("on", "开启 Search web"), ("off", "关闭 Search web")],
    "/parent": [("clear", "清空 parentMessageId")],
    "/model": [("clear", "清空模型，使用默认模型")],
    "/source": [
        ("add", "添加来源分组"),
        ("remove", "移除来源分组"),
        ("set", "覆盖来源分组"),
        ("clear", "清空来源分组"),
    ],
    "/teamspace": [
        ("add", "添加 teamspace"),
        ("remove", "移除 teamspace"),
        ("set", "覆盖 teamspace"),
        ("clear", "清空 teamspace"),
    ],
    "/asset": [
        ("add", "添加资产"),
        ("remove", "移除资产"),
        ("set", "覆盖资产"),
        ("clear", "清空资产"),
    ],
}

SOURCE_GROUP_COMPLETIONS = [
    ("sana-ai:meeting", "Meetings"),
    ("sana-ai:website-page", "Webpages"),
    ("sana-ai:file", "File uploads"),
]

CLI_STYLE = (
    Style.from_dict(
        {
            "brand": "bold #00afff",
            "muted": "#8a8a8a",
            "prompt": "bold #00ff87",
            "toolbar": "reverse #444444",
        }
    )
    if Style is not None
    else None
)


class SlashCommandCompleter(Completer):
    def get_completions(self, document, complete_event):
        if Completion is None:
            return

        text = document.text_before_cursor
        if not text.startswith("/"):
            return

        tokens = text.split()
        ends_with_space = text.endswith(" ")

        if len(tokens) <= 1 and not ends_with_space:
            word = tokens[0] if tokens else text
            for command, description in COMMAND_DESCRIPTIONS.items():
                if command.startswith(word):
                    yield Completion(command, start_position=-len(word), display_meta=description)
            return

        command = tokens[0]
        current_word = "" if ends_with_space else tokens[-1]
        arg_index = len(tokens) - 1 if not ends_with_space else len(tokens)

        suggestions = ARG_COMPLETIONS.get(command, [])
        if command in {"/source"} and arg_index >= 2 and (not tokens[1:] or tokens[1] != "clear"):
            suggestions = SOURCE_GROUP_COMPLETIONS

        for value, description in suggestions:
            if value.startswith(current_word):
                yield Completion(value, start_position=-len(current_word), display_meta=description)


def prompt_message(state: ChatState):
    model = state.model_id or "default"
    create = state.intent_type.replace("create-", "") if state.intent_type else "chat"
    web = "web:on" if state.web_search else "web:off"
    context = f" {state.chat_id[:6]} {model} {create} {web}"
    return [
        ("class:brand", "sana"),
        ("class:muted", context),
        ("", "\n"),
        ("class:prompt", "› "),
    ]


def bottom_toolbar(state: ChatState):
    parent = state.parent_message_id[:8] if state.parent_message_id else "none"
    return [
        (
            "class:toolbar",
            f" / 指令  Tab 补全  Ctrl+C 退出   parent:{parent}  sources:{len(state.source_type_groups)}  teamspaces:{len(state.teamspace_ids)} ",
        )
    ]


def make_prompt_session(state: ChatState):
    if PromptSession is None:
        return None
    return PromptSession(
        completer=SlashCommandCompleter(),
        complete_while_typing=True,
        reserve_space_for_menu=10,
        bottom_toolbar=lambda: bottom_toolbar(state),
        style=CLI_STYLE,
    )


def choose_slash_command() -> str | None:
    print("可选指令：")
    for index, (command, description) in enumerate(MENU_ITEMS, start=1):
        print(f"  {index}. {command:<12} {description}")

    choice = input("选择编号，或直接输入 / 指令，直接回车取消: ").strip()
    if not choice:
        return None
    if choice.isdigit():
        index = int(choice)
        if 1 <= index <= len(MENU_ITEMS):
            command = MENU_ITEMS[index - 1][0]
            if command in {"/model", "/create", "/source", "/teamspace", "/web"}:
                extra = input(f"{command} 的参数，直接回车表示只查看/取消: ").strip()
                return f"{command} {extra}".strip()
            return command
    if not choice.startswith("/"):
        choice = f"/{choice}"
    return choice


def print_status(state: ChatState) -> None:
    print(f"会话链接: {state.chat_url}")
    print(f"chat_id: {state.chat_id}")
    print(f"parentMessageId: {state.parent_message_id or '(无)'}")
    print(f"模型: {state.model_id or '(默认)'}")
    print(f"Create: {state.intent_type or '(默认)'}")
    print(f"Search web: {'开启' if state.web_search else '关闭'}")
    print(f"sourceTypeGroups: {state.source_type_groups or '(空)'}")
    print(f"teamspaceIds: {state.teamspace_ids or '(空)'}")
    print(f"assetIds: {state.asset_ids or '(空)'}")


def print_models(state: ChatState) -> None:
    for model in list_available_models(workspace_id=state.workspace_id, cookie=state.cookie):
        value = model.get("value") or model.get("modelName") or ""
        label = model.get("label") or value
        description = model.get("description") or ""
        print(f"{value}\t{label}\t{description}")


def print_chats(state: ChatState, limit_text: str | None) -> None:
    limit = 15
    if limit_text:
        try:
            limit = int(limit_text)
        except ValueError:
            print("数量必须是整数。")
            return
    for chat in list_recent_chats(workspace_id=state.workspace_id, cookie=state.cookie, limit=limit):
        chat_id = chat.get("id") or ""
        name = chat.get("name") or "(未命名)"
        modified_at = chat.get("modifiedAtEpochMs") or ""
        url = f"{BASE_URL}/{state.workspace_id}/agent/{chat_id}" if chat_id else ""
        print(f"{chat_id}\t{name}\t修改时间={modified_at}\t{url}")


def print_sources(state: ChatState) -> None:
    groups = list_available_source_type_groups(workspace_id=state.workspace_id, cookie=state.cookie)
    for key, meta in groups.items():
        display_name = meta.get("displayName") or key
        description = meta.get("description") or ""
        print(f"{key}\t{display_name}\t{description}")


def print_teamspaces(state: ChatState) -> None:
    for teamspace in list_available_teamspaces(workspace_id=state.workspace_id, cookie=state.cookie):
        teamspace_id = teamspace.get("id") or ""
        name = teamspace.get("name") or "(未命名)"
        role = teamspace.get("role") or ""
        visibility = teamspace.get("visibility") or ""
        print(f"{teamspace_id}\t{name}\t角色={role}\t可见性={visibility}")


def update_list(current: list[str], action: str, values: list[str]) -> list[str]:
    if action == "clear":
        return []
    if action == "set":
        return values
    if action == "add":
        result = list(current)
        for value in values:
            if value not in result:
                result.append(value)
        return result
    if action == "remove":
        return [value for value in current if value not in values]
    raise ValueError("动作必须是 add、remove、set 或 clear。")


def handle_command(state: ChatState, line: str) -> bool:
    if line == "/":
        selected = choose_slash_command()
        if not selected:
            return True
        line = selected

    try:
        parts = shlex.split(line)
    except ValueError as exc:
        print(f"指令解析失败: {exc}")
        return True

    if not parts:
        return True

    command = parts[0].lower()
    args = parts[1:]

    try:
        if command in {"/exit", "/quit"}:
            return False
        if command in {"/help", "/?"}:
            print_help()
        elif command == "/status":
            print_status(state)
        elif command == "/new":
            state.chat_id = args[0] if args else nanoid()
            state.parent_message_id = None
            print(f"已切换到新会话: {state.chat_url}")
        elif command == "/chat":
            if not args:
                print("用法: /chat <chat_id>")
            else:
                state.chat_id = args[0]
                state.parent_message_id = None
                print(f"已切换会话: {state.chat_url}")
        elif command == "/parent":
            if not args or args[0] == "clear":
                state.parent_message_id = None
            else:
                state.parent_message_id = args[0]
            print(f"parentMessageId: {state.parent_message_id or '(无)'}")
        elif command == "/load-parent":
            state.parent_message_id = load_latest_parent_message_id(state)
            print(f"parentMessageId: {state.parent_message_id or '(未找到)'}")
        elif command == "/chats":
            print_chats(state, args[0] if args else None)
        elif command == "/models":
            print_models(state)
        elif command == "/model":
            if not args:
                print(f"当前模型: {state.model_id or '(默认)'}")
            elif args[0] == "clear":
                state.model_id = None
                print("已清空模型，使用默认模型。")
            else:
                state.model_id = args[0]
                print(f"已设置模型: {state.model_id}")
        elif command == "/create":
            if not args or args[0] == "none":
                state.intent_type = None
            elif args[0] == "doc":
                state.intent_type = "create-doc"
            elif args[0] == "image":
                state.intent_type = "create-image"
            elif args[0] in {"create-doc", "create-image"}:
                state.intent_type = args[0]
            else:
                print("可选值: none、doc、image、create-doc、create-image")
                return True
            print(f"Create: {state.intent_type or '(默认)'}")
        elif command == "/sources":
            print_sources(state)
        elif command == "/source":
            if not args:
                print(f"sourceTypeGroups: {state.source_type_groups or '(空)'}")
            else:
                state.source_type_groups = update_list(state.source_type_groups, args[0], args[1:])
                print(f"sourceTypeGroups: {state.source_type_groups or '(空)'}")
        elif command == "/teamspaces":
            print_teamspaces(state)
        elif command == "/teamspace":
            if not args:
                print(f"teamspaceIds: {state.teamspace_ids or '(空)'}")
            else:
                state.teamspace_ids = update_list(state.teamspace_ids, args[0], args[1:])
                print(f"teamspaceIds: {state.teamspace_ids or '(空)'}")
        elif command == "/asset":
            if not args:
                print(f"assetIds: {state.asset_ids or '(空)'}")
            else:
                state.asset_ids = update_list(state.asset_ids, args[0], args[1:])
                print(f"assetIds: {state.asset_ids or '(空)'}")
        elif command == "/web":
            if not args:
                print(f"Search web: {'开启' if state.web_search else '关闭'}")
            elif args[0] in {"on", "true", "1", "开", "开启"}:
                state.web_search = True
                print("Search web: 开启")
            elif args[0] in {"off", "false", "0", "关", "关闭"}:
                state.web_search = False
                print("Search web: 关闭")
            else:
                print("用法: /web on 或 /web off")
        else:
            print("未知指令。输入 /help 查看帮助。")
    except RuntimeError as exc:
        print(f"请求失败: {exc}")
    except ValueError as exc:
        print(str(exc))

    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Sana 连续对话命令行客户端。", add_help=False)
    parser.add_argument("-h", "--help", action="help", help="显示帮助后退出。")
    parser.add_argument("--workspace-id", default=DEFAULT_WORKSPACE_ID)
    parser.add_argument("--chat-id", default=None, help="启动时使用的会话 id。不传则新建。")
    parser.add_argument("--cookie", default=os.environ.get("SANA_COOKIE"), help="已登录的 Cookie 请求头内容。")
    parser.add_argument("--model", default=None, help="启动时使用的模型值。")
    parser.add_argument("--no-web-search", action="store_true", help="启动时关闭 Search web。")
    args = parser.parse_args()

    cookie = args.cookie or input("请粘贴已登录的 Sana Cookie 请求头: ").strip()
    if not cookie:
        print("缺少 Cookie。", file=sys.stderr)
        return 2

    state = ChatState(
        workspace_id=args.workspace_id,
        cookie=normalize_cookie(cookie),
        chat_id=args.chat_id or nanoid(),
        model_id=args.model,
        web_search=not args.no_web_search,
    )

    print("Sana 连续对话已启动。普通输入直接发送，输入 / 打开指令菜单，输入 /exit 退出。")
    print(f"会话链接: {state.chat_url}")
    if PromptSession is not None:
        print("已启用 CLI 风格输入：输入 / 弹出指令，方向键选择，Tab 或 Enter 接受。")
    if args.chat_id:
        try:
            state.parent_message_id = load_latest_parent_message_id(state)
            if state.parent_message_id:
                print(f"已加载 parentMessageId: {state.parent_message_id}")
        except RuntimeError as exc:
            print(f"加载历史 parentMessageId 失败: {exc}")

    prompt_session = make_prompt_session(state)

    while True:
        try:
            if prompt_session:
                line = prompt_session.prompt(prompt_message(state)).strip()
            else:
                line = input("\nsana › ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not line:
            continue
        if line.startswith("/"):
            if not handle_command(state, line):
                break
            continue

        try:
            result = send_message(state, line)
        except RuntimeError as exc:
            print(f"请求失败: {exc}")
            continue

        if result.assistant_message_id:
            state.parent_message_id = result.assistant_message_id
            print(f"[parentMessageId 已更新: {state.parent_message_id}]", file=sys.stderr)

    print("已退出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
