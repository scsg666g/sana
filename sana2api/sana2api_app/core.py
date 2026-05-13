#!/usr/bin/env python3
"""OpenAI-compatible proxy for Sana.

Implements a small subset of the OpenAI API:
- POST /v1/responses
- GET /v1/models
- GET /v1/mode (alias for clients that use the typo)

The implementation intentionally uses only the Python standard library so the
proxy can run in a fresh environment.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import random
import re
import socket
import string
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterable, Iterator


SANA_BASE_URL = "https://sana.ai"
DEFAULT_WORKSPACE_ID = "V4Tmyc6MTjbt"
ID_ALPHABET = string.ascii_letters + string.digits
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
)
SERVER_STARTED_AT = int(time.time())
SERVER_STARTED_AT_ISO = time.strftime("%Y-%m-%dT%H:%M:%S%z")
SERVER_PID = os.getpid()


def server_code_version() -> str:
    try:
        return hashlib.sha1(Path(__file__).read_bytes()).hexdigest()[:12]
    except OSError:
        return hashlib.sha1(f"{__name__}:{SANA_BASE_URL}".encode("utf-8")).hexdigest()[:12]


SERVER_CODE_VERSION = server_code_version()

RESPONSE_STORE_LOCK = threading.Lock()
RESPONSE_STORE: dict[str, "StoredResponse"] = {}
CONVERSATION_STORE: dict[str, str] = {}
OUTPUT_ITEM_STORE: dict[str, "StoredResponse"] = {}
THREAD_STORE: dict[str, "StoredResponse"] = {}
TOOL_DIAGNOSTICS_LOCK = threading.Lock()
LAST_TOOL_DIAGNOSTICS: dict[str, Any] = {}
CODEX_SKILLS_CACHE_LOCK = threading.Lock()
CODEX_SKILLS_CACHE_KEY: tuple[str, int, tuple[tuple[str, int, int], ...]] | None = None
CODEX_SKILLS_CACHE_VALUE: list["CodexSkill"] = []
TOOLS_PROMPT_CACHE_LOCK = threading.Lock()
TOOLS_PROMPT_CACHE: dict[tuple[str, str, int, int, int], str] = {}
CLIENT_DISCONNECT_EXCEPTIONS = (BrokenPipeError, ConnectionAbortedError, ConnectionResetError)
CONTINUATION_PROTOCOL_UNCHANGED_MARKER = "Tool protocol unchanged from earlier in this Sana conversation."
TOOL_RESULT_CONTEXT_MARKER = "Tool result received from the client environment."


@dataclass
class StoredResponse:
    chat_id: str
    assistant_message_id: str | None
    output_item_id: str | None
    model: str
    created_at: int
    tools_signature: str
    tools: Any | None
    latest_user_text: str | None


@dataclass
class ResponseContext:
    chat_id: str
    parent_message_id: str | None
    previous_response_id: str | None
    conversation_id: str | None
    thread_id: str | None
    model: str
    is_continuation: bool
    previous_tools_signature: str | None
    previous_tools: Any | None
    previous_latest_user_text: str | None


@dataclass
class SanaResult:
    text: str
    assistant_message_id: str | None
    model: str | None
    finish_reason: str | None
    tool_call_events: list[Any] | None = None


@dataclass
class ParsedToolCall:
    name: str
    arguments: str
    kind: str
    call_id: str
    item_id: str
    namespace: str | None = None


@dataclass
class CodexSkill:
    name: str
    description: str
    path: str
    body: str


class ProxyError(Exception):
    def __init__(self, status: int, message: str, error_type: str = "invalid_request_error"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.error_type = error_type


class SanaHTTPError(ProxyError):
    pass


def nanoid(size: int = 12) -> str:
    return "".join(random.SystemRandom().choice(ID_ALPHABET) for _ in range(size))


def openai_id(prefix: str) -> str:
    return f"{prefix}_{nanoid(24)}"


def normalize_cookie(raw: str) -> str:
    cookie = raw.strip()
    if cookie.lower().startswith("cookie:"):
        cookie = cookie.split(":", 1)[1].strip()
    cookie = " ".join(cookie.split())
    if cookie and "=" not in cookie:
        cookie = f"sana-ai-session={cookie}"
    return cookie


def parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on", "enable", "enabled"}
    return default


def env_int(name: str, default: int, minimum: int = 0, maximum: int | None = None) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def prompt_initial_context_mode() -> str:
    mode = os.environ.get("SANA2API_INITIAL_CONTEXT_MODE", "compact").strip().lower()
    if mode in {"full", "compact"}:
        return mode
    return "compact"


def prompt_tools_detail_mode() -> str:
    mode = os.environ.get("SANA2API_TOOLS_DETAIL_MODE", "compact").strip().lower()
    if mode in {"full", "compact"}:
        return mode
    return "compact"


def continuation_protocol_mode() -> str:
    mode = os.environ.get("SANA2API_CONTINUATION_PROTOCOL_MODE", "auto").strip().lower()
    if mode in {"compact", "names", "minimal", "auto"}:
        return mode
    return "auto"


def tool_result_context_mode() -> str:
    mode = os.environ.get("SANA2API_TOOL_RESULT_CONTEXT_MODE", "auto").strip().lower()
    if mode in {"compact", "minimal", "auto"}:
        return mode
    return "auto"


def sana_first_tool_decision_enabled() -> bool:
    return parse_bool(os.environ.get("SANA2API_SANA_FIRST_TOOL_DECISION"), default=True)


def sana_first_retry_mode() -> str:
    mode = os.environ.get("SANA2API_SANA_FIRST_RETRY_MODE", "protocol_only").strip().lower()
    if mode in {"auto", "protocol_only", "off"}:
        return mode
    return "protocol_only"


def sana_first_protocol_only_retry_enabled() -> bool:
    return sana_first_tool_decision_enabled() and sana_first_retry_mode() == "protocol_only"


def prompt_instructions_limit() -> int:
    return env_int("SANA2API_PROMPT_INSTRUCTIONS_LIMIT", 1800, minimum=0)


def prompt_tool_description_limit() -> int:
    return env_int("SANA2API_PROMPT_TOOL_DESCRIPTION_LIMIT", 180, minimum=40, maximum=1200)


def prompt_tool_arguments_limit() -> int:
    return env_int("SANA2API_PROMPT_TOOL_ARGUMENTS_LIMIT", 8, minimum=0, maximum=200)


def prompt_metadata_limit() -> int:
    return env_int("SANA2API_PROMPT_METADATA_LIMIT", 1200, minimum=0)


def tools_prompt_cache_limit() -> int:
    return env_int("SANA2API_TOOLS_PROMPT_CACHE_LIMIT", 128, minimum=8, maximum=2048)


def clone_stored_tools_enabled() -> bool:
    return parse_bool(os.environ.get("SANA2API_CLONE_STORED_TOOLS"), default=False)


def codex_model_template_slug() -> str:
    return os.environ.get("SANA2API_CODEX_MODEL_TEMPLATE", "gpt-5.5").strip() or "gpt-5.5"


def stepwise_agentic_mode() -> str:
    mode = os.environ.get("SANA2API_STEPWISE_AGENTIC", "auto").strip().lower()
    if mode in {"0", "false", "no", "off", "disable", "disabled"}:
        return "off"
    if mode in {"1", "true", "yes", "on", "enable", "enabled", "always"}:
        return "always"
    return "auto"


def stepwise_agentic_score_threshold() -> int:
    return env_int("SANA2API_STEPWISE_AGENTIC_SCORE", 3, minimum=1, maximum=20)


def stepwise_agentic_text_threshold() -> int:
    return env_int("SANA2API_STEPWISE_AGENTIC_TEXT_LIMIT", 160, minimum=40)


def prompt_tool_output_limit() -> int:
    return env_int("SANA2API_PROMPT_TOOL_OUTPUT_LIMIT", 12000, minimum=0)


def prompt_tool_exchange_limit() -> int:
    return env_int("SANA2API_PROMPT_TOOL_EXCHANGE_LIMIT", 24000, minimum=0)


def debug_enabled() -> bool:
    return parse_bool(os.environ.get("SANA2API_DEBUG"), default=False)


def debug_redact_enabled() -> bool:
    return parse_bool(os.environ.get("SANA2API_DEBUG_REDACT"), default=True)


def debug_body_limit() -> int:
    raw = os.environ.get("SANA2API_DEBUG_BODY_LIMIT", "0")
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def debug_file_path() -> str:
    return os.environ.get("SANA2API_DEBUG_FILE", "").strip()


def debug_instructions_limit() -> int:
    raw = os.environ.get("SANA2API_DEBUG_INSTRUCTIONS_LIMIT", os.environ.get("SANA2API_DEBUG_TEXT_LIMIT", "50"))
    try:
        return max(0, int(raw))
    except ValueError:
        return 50


def sana_agentic_timeout_seconds() -> int:
    raw = os.environ.get("SANA2API_AGENTIC_TIMEOUT_SECONDS", "120")
    try:
        return min(300, max(15, int(raw)))
    except ValueError:
        return 120


def should_redact_key(key: str) -> bool:
    lowered = key.lower()
    return any(
        token in lowered
        for token in (
            "authorization",
            "cookie",
            "api-key",
            "apikey",
            "access_token",
            "refresh_token",
            "session",
            "secret",
            "password",
            "sana_cookie",
            "sana-cookie",
        )
    )


def redact_value(value: Any) -> str:
    text = str(value)
    if not text:
        return ""
    if len(text) <= 12:
        return "<redacted>"
    return f"{text[:6]}...{text[-4:]} <redacted>"


def redact_debug_data(value: Any, key: str | None = None) -> Any:
    if not debug_redact_enabled():
        return compact_debug_data(value, key)
    if key and should_redact_key(key):
        return redact_value(value)
    if key and key.lower() == "tools" and isinstance(value, list):
        compacted = [redact_debug_data(item) for item in value[:2]]
        if len(value) > 2:
            compacted.append({"omitted_tools": len(value) - 2})
        return compacted
    if isinstance(value, dict):
        return {str(k): redact_debug_data(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_debug_data(item) for item in value]
    return compact_debug_data(value, key)


def compact_debug_data(value: Any, key: str | None = None) -> Any:
    if key and key.lower() == "tools" and isinstance(value, list):
        compacted = [compact_debug_data(item) for item in value[:2]]
        if len(value) > 2:
            compacted.append({"omitted_tools": len(value) - 2})
        return compacted
    if isinstance(value, dict):
        return {str(k): compact_debug_data(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [compact_debug_data(item) for item in value]
    if isinstance(value, str) and key and key.lower() == "instructions":
        limit = debug_instructions_limit()
        if limit and len(value) > limit:
            return f"{value[:limit]}... <omitted {len(value) - limit} chars>"
    return value


def debug_json(value: Any) -> str:
    redacted = redact_debug_data(value)
    try:
        text = json.dumps(redacted, ensure_ascii=False, indent=2, default=str)
    except TypeError:
        text = str(redacted)
    limit = debug_body_limit()
    if limit and len(text) > limit:
        return f"{text[:limit]}\n... <truncated {len(text) - limit} chars>"
    return text


def headers_to_dict(headers: Any) -> dict[str, str]:
    if hasattr(headers, "items"):
        return {str(key): str(value) for key, value in headers.items()}
    return dict(headers)


def debug_log(label: str, payload: Any | None = None) -> None:
    if not debug_enabled():
        return
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    lines = [f"\n[sana2api debug {timestamp}] {label}"]
    if payload is not None:
        lines.append(debug_json(payload))
    text = "\n".join(lines)
    print(text, file=sys.stderr)
    path = debug_file_path()
    if path:
        try:
            with open(path, "a", encoding="utf-8") as log_file:
                log_file.write(text)
                log_file.write("\n")
        except OSError as exc:
            print(f"failed to write debug log file {path}: {exc}", file=sys.stderr)


def update_tool_diagnostics(payload: dict[str, Any]) -> None:
    with TOOL_DIAGNOSTICS_LOCK:
        LAST_TOOL_DIAGNOSTICS.clear()
        LAST_TOOL_DIAGNOSTICS.update(payload)


def current_tool_diagnostics() -> dict[str, Any]:
    with TOOL_DIAGNOSTICS_LOCK:
        return dict(LAST_TOOL_DIAGNOSTICS)


def load_dotenv() -> None:
    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parent / ".env",
        Path(__file__).resolve().parent.parent / ".env",
    ]
    for path in candidates:
        if not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip().lstrip("\ufeff")
            value = value.strip().strip('"').strip("'")
            if key and (key not in os.environ or os.environ.get(key, "") == ""):
                os.environ[key] = value


def iter_sse_events(response: Iterable[bytes]) -> Iterator[str]:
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


def normalize_sana_model(model: str | None) -> str | None:
    if not model:
        return None
    value = str(model).strip()
    if not value:
        return None
    if value.lower() in {"sana", "default", "auto"}:
        return None
    if ":" in value:
        prefix, candidate = value.split(":", 1)
        if prefix and candidate and re.fullmatch(r"[A-Za-z0-9_.-]+", prefix):
            return candidate
    # Codex model template names are proxy metadata, not Sana languageModel ids.
    # Keep them usable in Codex UI by mapping them to the configured Sana default.
    if re.fullmatch(r"gpt-\d+(?:\.\d+)?(?:-codex)?", value, re.IGNORECASE):
        return None
    return value


def build_sana_payload(
    prompt: str,
    *,
    web_search: bool,
    model: str | None,
    parent_message_id: str | None,
    intent_type: str | None,
    asset_ids: list[str],
    teamspace_ids: list[str],
    source_type_groups: list[str],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "version": 0,
        "assetIds": asset_ids,
        "teamspaceIds": teamspace_ids,
        "sourceTypeGroups": source_type_groups,
        "isWebSearchEnabled": web_search,
        "userMessage": {
            "parts": [{"type": "text", "text": prompt}],
            "id": f"msg-{nanoid()}",
            "role": "user",
        },
    }
    normalized_model = normalize_sana_model(model)
    if normalized_model:
        payload["languageModel"] = normalized_model
    if parent_message_id:
        payload["parentMessageId"] = parent_message_id
    if intent_type:
        payload["intent"] = {"type": intent_type}
    return payload


class SanaClient:
    def __init__(self, *, cookie: str, workspace_id: str):
        if not cookie:
            raise ProxyError(500, "SANA_COOKIE is not configured", "server_error")
        self.cookie = normalize_cookie(cookie)
        self.workspace_id = workspace_id

    def _headers(self, *, accept: str, referer: str | None = None) -> dict[str, str]:
        return {
            "Accept": accept,
            "Origin": SANA_BASE_URL,
            "Referer": referer or f"{SANA_BASE_URL}/{self.workspace_id}/agent",
            "sana-ai-workspace-id": self.workspace_id,
            "User-Agent": DEFAULT_USER_AGENT,
            "Cookie": self.cookie,
        }

    def request_json(self, url: str) -> Any:
        headers = self._headers(accept="*/*")
        request = urllib.request.Request(
            url,
            method="GET",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                response_text = response.read().decode("utf-8")
                return json.loads(response_text)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            diagnostic = (
                f"Sana HTTP {exc.code}: {detail}; "
                f"chat_id={chat_id}; prompt_chars={len(prompt)}; body_bytes={len(body)}"
            )
            if exc.code >= 500 and len(prompt) > prompt_tool_exchange_limit():
                diagnostic += "; request may be too large for Sana, reduce SANA2API_PROMPT_TOOL_EXCHANGE_LIMIT"
            raise SanaHTTPError(exc.code, diagnostic, "sana_error") from exc
        except urllib.error.URLError as exc:
            raise SanaHTTPError(502, f"Sana request failed: {exc}", "sana_error") from exc

    def list_models(self) -> list[dict[str, Any]]:
        url = f"{SANA_BASE_URL}/x-api/trpc/assistant.listAvailableModels"
        payload = self.request_json(url)
        data = payload.get("result", {}).get("data", [])
        return data if isinstance(data, list) else []

    def send_message_events(
        self,
        *,
        chat_id: str,
        prompt: str,
        web_search: bool,
        model: str | None,
        parent_message_id: str | None,
        intent_type: str | None,
        asset_ids: list[str],
        teamspace_ids: list[str],
        source_type_groups: list[str],
    ) -> Iterator[dict[str, Any]]:
        url = f"{SANA_BASE_URL}/x-api/agent-v2/chat/{chat_id}/messages"
        payload = build_sana_payload(
            prompt,
            web_search=web_search,
            model=model,
            parent_message_id=parent_message_id,
            intent_type=intent_type,
            asset_ids=asset_ids,
            teamspace_ids=teamspace_ids,
            source_type_groups=source_type_groups,
        )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            **self._headers(
                accept="text/event-stream",
                referer=f"{SANA_BASE_URL}/{self.workspace_id}/agent/{chat_id}",
            ),
            "Content-Type": "application/json",
        }
        request = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers=headers,
        )

        timeout_seconds = sana_agentic_timeout_seconds()
        deadline = time.monotonic() + timeout_seconds
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                for event_data in iter_sse_events(response):
                    if time.monotonic() > deadline:
                        raise SanaHTTPError(
                            504,
                            f"Sana generation timed out after {timeout_seconds}s; retry with a smaller request or increase SANA2API_AGENTIC_TIMEOUT_SECONDS.",
                            "sana_timeout",
                        )
                    if event_data == "[DONE]":
                        break
                    try:
                        event = json.loads(event_data)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(event, dict):
                        yield event
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise SanaHTTPError(exc.code, f"Sana HTTP {exc.code}: {detail}", "sana_error") from exc
        except (socket.timeout, TimeoutError) as exc:
            raise SanaHTTPError(
                504,
                f"Sana generation timed out after {timeout_seconds}s; retry with a smaller request or increase SANA2API_AGENTIC_TIMEOUT_SECONDS.",
                "sana_timeout",
            ) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                raise SanaHTTPError(
                    504,
                    f"Sana generation timed out after {timeout_seconds}s; retry with a smaller request or increase SANA2API_AGENTIC_TIMEOUT_SECONDS.",
                    "sana_timeout",
                ) from exc
            raise SanaHTTPError(502, f"Sana request failed: {exc}", "sana_error") from exc

    def send_message(self, **kwargs: Any) -> SanaResult:
        parts: list[str] = []
        assistant_message_id: str | None = None
        used_model: str | None = None
        finish_reason: str | None = None
        tool_call_events: list[Any] = []

        for event in self.send_message_events(**kwargs):
            event_type = event.get("type")
            if event_type == "start":
                assistant_message_id = event.get("messageId") or assistant_message_id
            elif event_type == "text-delta":
                parts.append(str(event.get("delta", "")))
            elif event_type == "data-sana-event":
                data = event.get("data") or {}
                if isinstance(data, dict) and data.get("type") == "current-model":
                    payload = data.get("payload") or {}
                    if isinstance(payload, dict):
                        used_model = payload.get("modelId") or used_model
            elif event_type == "finish":
                finish_reason = event.get("finishReason") or finish_reason
            if event_may_contain_tool_call(event) and len(tool_call_events) < tool_call_event_limit():
                tool_call_events.append(event)

        return SanaResult(
            text="".join(parts),
            assistant_message_id=assistant_message_id,
            model=used_model,
            finish_reason=finish_reason,
            tool_call_events=tool_call_events,
        )


def get_configured_cookie(headers: Any) -> str:
    header_cookie = headers.get("X-Sana-Cookie")
    return header_cookie or os.environ.get("SANA_COOKIE", "")


def get_configured_workspace(headers: Any, body: dict[str, Any] | None = None) -> str:
    body = body or {}
    metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
    return (
        str(body.get("sana_workspace_id") or "")
        or str(metadata.get("sana_workspace_id") or "")
        or headers.get("X-Sana-Workspace-Id")
        or os.environ.get("SANA_WORKSPACE_ID")
        or DEFAULT_WORKSPACE_ID
    )


def require_proxy_auth(headers: Any) -> None:
    expected = os.environ.get("SANA2API_API_KEY")
    if not expected:
        return
    auth = headers.get("Authorization", "")
    if auth != f"Bearer {expected}":
        raise ProxyError(401, "Invalid or missing API key", "authentication_error")


def content_to_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [content_to_text(item) for item in content]
        return "\n".join(part for part in parts if part)
    if isinstance(content, dict):
        if "text" in content and isinstance(content["text"], str):
            return content["text"]
        if "content" in content:
            return content_to_text(content["content"])
        if "input_text" in content:
            return content_to_text(content["input_text"])
        return ""
    return str(content)


def request_input_value(body: dict[str, Any]) -> Any:
    input_value = body.get("input")
    if input_value is None and "messages" in body:
        input_value = body.get("messages")
    return input_value


def sanitize_tool_output_text(text: str) -> str:
    if not text:
        return ""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    filtered: list[str] = []
    skip_profile_block = False
    for raw_line in lines:
        line = raw_line.strip()
        lowered = line.lower()
        if "profile.ps1" in lowered or "about_execution_policies" in lowered:
            skip_profile_block = True
            continue
        if skip_profile_block:
            if not line:
                skip_profile_block = False
            continue
        filtered.append(raw_line)
    cleaned = "\n".join(filtered).strip()
    if cleaned:
        return cleaned
    return "No relevant command output."


def compact_tool_output_text(text: str) -> str:
    cleaned = sanitize_tool_output_text(text)
    limit = prompt_tool_output_limit()
    if not limit or len(cleaned) <= limit:
        return cleaned
    lines = cleaned.splitlines()
    important_markers = (
        "abort",
        "assert",
        "cannot",
        "denied",
        "error",
        "exception",
        "exit code",
        "failed",
        "failure",
        "fatal",
        "file not found",
        "not recognized",
        "permission",
        "syntaxerror",
        "traceback",
        "warning",
        "no such file",
        "找不到",
        "错误",
        "异常",
        "失败",
        "拒绝",
        "权限",
        "不存在",
    )
    context_markers = (
        "---",
        "changed",
        "created",
        "failed",
        "full_name",
        "length",
        "modified",
        "path",
        "target:",
        "workspace:",
        "wrote_file",
        "write_complete",
        "verify_ok",
        "project_created",
        "top-level entries:",
        "files:",
    )

    selected_indexes: set[int] = set()

    def add_window(index: int, before: int = 2, after: int = 4) -> None:
        start = max(0, index - before)
        end = min(len(lines), index + after + 1)
        for line_index in range(start, end):
            selected_indexes.add(line_index)

    head_count = max(8, min(30, limit // 220 or 8))
    tail_count = max(10, min(40, limit // 180 or 10))
    for index in range(min(head_count, len(lines))):
        selected_indexes.add(index)
    for index in range(max(0, len(lines) - tail_count), len(lines)):
        selected_indexes.add(index)

    for index, line in enumerate(lines):
        lowered = line.lower()
        if any(marker in lowered for marker in important_markers):
            add_window(index, before=3, after=8)
        elif any(marker in lowered for marker in context_markers):
            add_window(index, before=1, after=2)

    path_pattern = re.compile(r"([A-Za-z]:\\|[\\/])|(\.[A-Za-z0-9]{1,12}\b)")
    for index, line in enumerate(lines):
        if path_pattern.search(line):
            add_window(index, before=1, after=1)

    selected: list[str] = []
    last_index: int | None = None
    omitted_lines = 0
    for index in sorted(selected_indexes):
        if last_index is not None and index > last_index + 1:
            gap = index - last_index - 1
            omitted_lines += gap
            selected.append(f"... <omitted {gap} lines>")
        selected.append(lines[index])
        last_index = index

    compacted = "\n".join(selected).strip() or cleaned[:limit]
    if len(compacted) > limit:
        middle_marker = "\n... <middle truncated> ...\n"
        footer = f"\n... <tool output compacted from {len(cleaned)} chars; omitted lines: {omitted_lines}>"
        available = max(0, limit - len(middle_marker) - len(footer))
        if available <= 0:
            return compacted[:limit]
        head_chars = int(available * 0.7)
        tail_chars = available - head_chars
        compacted = (
            f"{compacted[:head_chars]}"
            f"{middle_marker}"
            f"{compacted[-tail_chars:] if tail_chars else ''}"
            f"{footer}"
        ).strip()
    else:
        compacted = (
            f"{compacted}\n"
            f"... <tool output compacted from {len(cleaned)} chars; omitted lines: {omitted_lines}>"
        )
    return compacted


def compact_tool_exchange_text(text: str) -> str:
    cleaned = text.strip()
    limit = prompt_tool_exchange_limit()
    if not limit or len(cleaned) <= limit:
        return cleaned
    marker = f"\n\n...[tool exchange truncated: {len(cleaned) - limit} chars omitted]...\n\n"
    available = max(0, limit - len(marker))
    head_limit = max(0, int(available * 0.65))
    tail_limit = max(0, available - head_limit)
    return f"{cleaned[:head_limit]}{marker}{cleaned[-tail_limit:] if tail_limit else ''}".strip()


def tool_call_event_limit() -> int:
    raw = os.environ.get("SANA2API_TOOL_CALL_EVENT_LIMIT", "200")
    try:
        return max(20, int(raw))
    except ValueError:
        return 200


def format_tool_output_for_prompt(output: Any) -> str:
    if output is None:
        return ""
    if isinstance(output, (dict, list)):
        if isinstance(output, dict):
            structured_text = structured_tool_output_text(output)
            if structured_text:
                return compact_tool_output_text(structured_text)
        return compact_tool_output_text(json_for_prompt(output))
    if not isinstance(output, str):
        return str(output)
    try:
        parsed = json.loads(output)
    except json.JSONDecodeError:
        return compact_tool_output_text(output)
    if isinstance(parsed, dict):
        structured_text = structured_tool_output_text(parsed)
        if structured_text:
            return compact_tool_output_text(structured_text)
    return compact_tool_output_text(json_for_prompt(parsed))


def structured_tool_output_text(value: dict[str, Any]) -> str | None:
    output = value.get("output")
    metadata = value.get("metadata")
    if not isinstance(output, str):
        return None
    parts: list[str] = []
    if isinstance(metadata, dict):
        exit_code = metadata.get("exit_code")
        duration = metadata.get("duration_seconds")
        if exit_code is not None:
            parts.append(f"Exit code: {exit_code}")
        if duration is not None:
            parts.append(f"Duration seconds: {duration}")
    parts.append("Output:")
    parts.append(sanitize_tool_output_text(output))
    return "\n".join(parts)


def format_tool_output_for_analysis(output: Any) -> str:
    if output is None:
        return ""
    if isinstance(output, (dict, list)):
        if isinstance(output, dict):
            structured_text = structured_tool_output_text(output)
            if structured_text:
                return structured_text
        return json_for_prompt(output)
    if not isinstance(output, str):
        return str(output)
    try:
        parsed = json.loads(output)
    except json.JSONDecodeError:
        return sanitize_tool_output_text(output)
    if isinstance(parsed, dict):
        structured_text = structured_tool_output_text(parsed)
        if structured_text:
            return structured_text
    return json_for_prompt(parsed)


def json_for_prompt(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, indent=2, default=str)
    except TypeError:
        return str(value)


def compact_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str)
    except TypeError:
        return json.dumps(str(value), ensure_ascii=False)


def fast_json_fingerprint(value: Any) -> str:
    try:
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    except TypeError:
        raw = json.dumps(str(value), ensure_ascii=False)
    return hashlib.blake2b(raw.encode("utf-8"), digest_size=16).hexdigest()


TOOL_CALL_EVENT_MARKERS = (
    "<tool_call",
    "<custom_tool_call",
    "response.output_item",
    "response.function_call_arguments",
    "response.custom_tool_call_input",
    "tool_call",
    "tool_calls",
    "toolcall",
    "toolcalls",
    "function_call",
    "function_calls",
    "functioncall",
    "functioncalls",
    "toolinvocation",
    "tool_invocation",
)


def event_may_contain_tool_call(value: Any) -> bool:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str).lower()
    except TypeError:
        text = str(value).lower()
    return any(marker in text for marker in TOOL_CALL_EVENT_MARKERS)


def one_line(value: Any, limit: int = 500) -> str:
    text = " ".join(str(value or "").split())
    if limit and len(text) > limit:
        return f"{text[:limit]}... <omitted {len(text) - limit} chars>"
    return text


INSTRUCTION_PRIORITY_PATTERN = re.compile(
    r"\b("
    r"must|never|required|only|tool|tools|function|custom|json|schema|"
    r"shell|powershell|filesystem|file|edit|write|command|terminal|"
    r"verify|test|build|run|implementation|sandbox|approval|secret|"
    r"response|final|format|error|retry|continue|autonomous"
    r")\b",
    re.IGNORECASE,
)


def bounded_text(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    return f"{text[:limit]}... <omitted {len(text) - limit} chars>"


def compact_instructions_for_prompt(instructions: Any) -> str:
    text = content_to_text(instructions).strip()
    if not text:
        return ""
    limit = prompt_instructions_limit()
    if limit <= 0 or len(text) <= limit:
        return text

    normalized_lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    selected: list[str] = []
    used = 0

    def add_line(raw_line: str) -> bool:
        nonlocal used
        line = raw_line.strip()
        if not line:
            return True
        if line in selected:
            return True
        projected = used + len(line) + 1
        if projected > limit:
            return False
        selected.append(line)
        used = projected
        return True

    intro_budget = max(300, min(700, limit // 3))
    intro_used = 0
    for raw_line in normalized_lines:
        line = raw_line.strip()
        if not line:
            continue
        if intro_used + len(line) + 1 > intro_budget:
            break
        if not add_line(line):
            break
        intro_used += len(line) + 1

    for raw_line in normalized_lines:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(("#", "-", "*")) or INSTRUCTION_PRIORITY_PATTERN.search(line):
            if not add_line(line):
                break

    compacted = "\n".join(selected).strip()
    if not compacted:
        compacted = bounded_text(text, limit)
    omitted = max(0, len(text) - len(compacted))
    if omitted:
        compacted = (
            "Compact excerpt of client instructions. Preserve the user's request, client tool protocol, "
            "safety constraints, and verification requirements; omitted text is lower-priority detail.\n"
            f"{compacted}\n... <compacted from {len(text)} chars; omitted about {omitted} chars>"
        )
    return compacted


def codex_skills_enabled() -> bool:
    return parse_bool(os.environ.get("SANA2API_CODEX_SKILLS"), default=True)


def codex_skills_dir() -> Path:
    configured = os.environ.get("SANA2API_CODEX_SKILLS_DIR", "").strip()
    if configured:
        return Path(configured)
    package_root = Path(__file__).resolve().parent.parent
    workspace_root = package_root.parent
    candidates = [
        workspace_root / "codex-main" / ".codex" / "skills",
        workspace_root / "codex" / ".codex" / "skills",
        package_root / "codex-main" / ".codex" / "skills",
        package_root / "codex" / ".codex" / "skills",
        Path(os.environ.get("CODEX_HOME", "")) / "skills" if os.environ.get("CODEX_HOME") else None,
        Path.home() / ".codex" / "skills",
    ]
    for candidate in candidates:
        if candidate and candidate.exists():
            return candidate
    return workspace_root / "codex-main" / ".codex" / "skills"


def codex_skill_body_limit() -> int:
    raw = os.environ.get("SANA2API_CODEX_SKILL_BODY_LIMIT", "2200")
    try:
        return max(300, int(raw))
    except ValueError:
        return 2200


def parse_skill_markdown(path: Path, text: str) -> CodexSkill:
    name = path.parent.name
    description = ""
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            frontmatter = parts[1]
            body = parts[2].lstrip()
            for raw_line in frontmatter.splitlines():
                if ":" not in raw_line:
                    continue
                key, value = raw_line.split(":", 1)
                key = key.strip().lower()
                value = value.strip().strip('"').strip("'")
                if key == "name" and value:
                    name = value
                elif key == "description" and value:
                    description = value
    if not description:
        for raw_line in body.splitlines():
            line = raw_line.strip()
            if line and not line.startswith("#"):
                description = line
                break
    return CodexSkill(name=name, description=description, path=str(path), body=body.strip())


def load_codex_skills() -> list[CodexSkill]:
    global CODEX_SKILLS_CACHE_KEY, CODEX_SKILLS_CACHE_VALUE
    if not codex_skills_enabled():
        return []
    root = codex_skills_dir()
    if not root.exists():
        return []
    paths = sorted(root.glob("*/SKILL.md"))
    fingerprint: list[tuple[str, int, int]] = []
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue
        fingerprint.append((str(path), stat.st_mtime_ns, stat.st_size))
    cache_key = (str(root), codex_skill_body_limit(), tuple(fingerprint))
    with CODEX_SKILLS_CACHE_LOCK:
        if CODEX_SKILLS_CACHE_KEY == cache_key:
            return list(CODEX_SKILLS_CACHE_VALUE)
    skills: list[CodexSkill] = []
    for path, _, _ in fingerprint:
        skill_path = Path(path)
        try:
            text = skill_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        skills.append(parse_skill_markdown(skill_path, text))
    with CODEX_SKILLS_CACHE_LOCK:
        CODEX_SKILLS_CACHE_KEY = cache_key
        CODEX_SKILLS_CACHE_VALUE = list(skills)
    return skills


def codex_models_json_candidates() -> list[Path]:
    package_root = Path(__file__).resolve().parent.parent
    workspace_root = package_root.parent
    configured = os.environ.get("SANA2API_CODEX_MODELS_JSON", "").strip()
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured))
    candidates.extend(
        [
            workspace_root / "codex-main" / "codex-rs" / "models-manager" / "models.json",
            workspace_root / "codex" / "codex-rs" / "models-manager" / "models.json",
            package_root / "codex-main" / "codex-rs" / "models-manager" / "models.json",
            package_root / "codex" / "codex-rs" / "models-manager" / "models.json",
        ]
    )
    return candidates


def codex_models_json_path() -> Path | None:
    for path in codex_models_json_candidates():
        if path.exists():
            return path
    return None


def load_codex_model_templates() -> list[dict[str, Any]]:
    path = codex_models_json_path()
    if not path:
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return []
    models = data.get("models") if isinstance(data, dict) else None
    return [model for model in models or [] if isinstance(model, dict)]


def fallback_codex_model_template() -> dict[str, Any]:
    return {
        "slug": "sana",
        "display_name": "Sana",
        "description": "Sana through sana2api, adapted for Codex CLI Responses API tools.",
        "default_reasoning_level": "medium",
        "supported_reasoning_levels": [{"effort": "medium", "description": "Default"}],
        "shell_type": "shell_command",
        "visibility": "list",
        "supported_in_api": True,
        "priority": 0,
        "additional_speed_tiers": [],
        "service_tiers": [],
        "availability_nux": None,
        "upgrade": None,
        "base_instructions": "You are Codex. Use the available tools to inspect, edit, and verify files.",
        "model_messages": None,
        "supports_reasoning_summaries": False,
        "default_reasoning_summary": "auto",
        "support_verbosity": False,
        "default_verbosity": None,
        "apply_patch_tool_type": "freeform",
        "web_search_tool_type": "text",
        "truncation_policy": {"mode": "tokens", "limit": 10000},
        "supports_parallel_tool_calls": False,
        "supports_image_detail_original": False,
        "context_window": 128000,
        "max_context_window": 128000,
        "auto_compact_token_limit": None,
        "effective_context_window_percent": 95,
        "experimental_supported_tools": [],
        "input_modalities": ["text", "image"],
        "supports_search_tool": False,
    }


def codex_model_template() -> dict[str, Any]:
    templates = load_codex_model_templates()
    wanted = codex_model_template_slug()
    if templates:
        for template in templates:
            if str(template.get("slug") or "") == wanted:
                return template
        for template in templates:
            if str(template.get("slug") or "").startswith(wanted):
                return template
        return templates[0]
    return fallback_codex_model_template()


def codex_model_info_for_sana(slug: str, display_name: str | None = None) -> dict[str, Any]:
    template = json.loads(json.dumps(codex_model_template(), ensure_ascii=False))
    template["slug"] = slug
    template["display_name"] = display_name or slug
    template["description"] = "Sana model exposed through sana2api with Codex CLI tool compatibility."
    template["shell_type"] = "shell_command"
    template["apply_patch_tool_type"] = "freeform"
    template["supported_in_api"] = True
    template["visibility"] = "list"
    template["priority"] = int(template.get("priority") or 0)
    template["supports_parallel_tool_calls"] = bool(template.get("supports_parallel_tool_calls", False))
    template["experimental_supported_tools"] = list(template.get("experimental_supported_tools") or [])
    template["input_modalities"] = list(template.get("input_modalities") or ["text"])
    return template


def codex_models_response_for_sana(model_ids: list[str]) -> dict[str, Any]:
    default_model = os.environ.get("SANA_MODEL", "").strip()
    slugs: list[tuple[str, str]] = [("sana", "Sana")]
    if default_model:
        slugs.append((f"sana:{default_model}", f"Sana {default_model}"))
    for model_id in model_ids:
        if not model_id:
            continue
        slugs.append((model_id, model_id))
        if not model_id.startswith("sana:"):
            slugs.append((f"sana:{model_id}", f"Sana {model_id}"))

    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    for slug, display_name in slugs:
        if slug in seen:
            continue
        seen.add(slug)
        models.append(codex_model_info_for_sana(slug, display_name))
    return {"models": models}


def skill_trigger_score(skill: CodexSkill, user_text: str) -> int:
    normalized = normalize_text_for_match(user_text)
    haystack = normalize_text_for_match(f"{skill.name} {skill.description}")
    request_tokens = set(re.findall(r"[a-z0-9]+", normalized))
    score = 0
    generic_tokens = {"codex", "openai", "github", "com", "http", "https"}
    name_tokens = [token for token in re.split(r"[^a-z0-9]+", skill.name.lower()) if token]
    for token in name_tokens:
        if token in generic_tokens:
            continue
        if token and token in request_tokens:
            score += 3
    trigger_groups: tuple[tuple[tuple[str, ...], tuple[str, ...], int], ...] = (
        (("review", "\u5ba1\u67e5", "\u4ee3\u7801\u5ba1\u67e5"), ("code-review",), 12),
        (("breaking", "\u7834\u574f\u6027"), ("breaking",), 10),
        (("test", "testing", "\u6d4b\u8bd5"), ("testing", "remote-tests", "test-tui"), 8),
        (("tui", "\u7ec8\u7aef ui"), ("test-tui",), 12),
        (("remote test", "\u8fdc\u7a0b\u6d4b\u8bd5"), ("remote-tests",), 12),
        (("github.com/openai/codex/issues", "bug", "\u7f3a\u9677"), ("codex-bug",), 14),
        (("issue digest", "\u95ee\u9898\u6c47\u603b"), ("codex-issue-digest",), 14),
        (("pull request", " pr ", "ci", "\u62c9\u53d6\u8bf7\u6c42"), ("babysit-pr", "codex-pr-body"), 10),
        (("pr body", "pull request body", "\u4fee\u6539 pr"), ("codex-pr-body",), 14),
    )
    padded = f" {normalized} "
    for request_markers, skill_markers, weight in trigger_groups:
        if any(marker in padded for marker in request_markers) and any(marker in haystack for marker in skill_markers):
            score += weight
    for token in re.split(r"[^a-z0-9]+", haystack):
        if token in generic_tokens:
            continue
        if len(token) >= 4 and token in request_tokens:
            score += 1
    return score


def select_codex_skills(user_text: str | None, *, max_skills: int = 4) -> list[CodexSkill]:
    if not user_text:
        return []
    scored: list[tuple[int, CodexSkill]] = []
    for skill in load_codex_skills():
        score = skill_trigger_score(skill, user_text)
        if score >= 3:
            scored.append((score, skill))
    scored.sort(key=lambda item: (-item[0], item[1].name))
    return [skill for _, skill in scored[:max_skills]]


def codex_skills_for_prompt(user_text: str | None) -> str:
    skills = load_codex_skills()
    if not skills:
        return ""
    selected = select_codex_skills(user_text)
    lines = [
        "Codex skills available from .codex/skills:",
        "Use these skill rules when the user request matches a skill. If no skill matches, continue with the general autonomous coding policy.",
    ]
    for skill in skills:
        lines.append(f"- {skill.name}: {one_line(skill.description, 260)}")
    if selected:
        limit = codex_skill_body_limit()
        lines.append("")
        lines.append("Matched Codex skill rules for this request:")
        for skill in selected:
            body = skill.body
            if len(body) > limit:
                body = f"{body[:limit]}... <omitted {len(body) - limit} chars>"
            lines.append(f"--- Skill: {skill.name} ({skill.path}) ---")
            lines.append(body)
    return "\n".join(lines)


def parse_tool_attributes(raw: str) -> dict[str, str]:
    attributes: dict[str, str] = {}
    for match in re.finditer(r"([A-Za-z_][\w:-]*)\s*=\s*(\"([^\"]*)\"|'([^']*)'|([^\s>]+))", raw):
        key = match.group(1)
        value = match.group(3) or match.group(4) or match.group(5) or ""
        attributes[key] = value
    return attributes


def tool_name_and_kind(tool: Any) -> tuple[str | None, str, str | None]:
    if not isinstance(tool, dict):
        return None, "function", None
    tool_type = str(tool.get("type") or "function")
    name = tool.get("name") or tool.get("function", {}).get("name")
    return str(name) if name else None, tool_type, None


def tool_kind_index(tools: Any) -> dict[str, tuple[str, str | None]]:
    if not isinstance(tools, list):
        return {}
    index: dict[str, tuple[str, str | None]] = {}
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        tool_type = str(tool.get("type") or "function")
        if tool_type == "namespace":
            namespace = str(tool.get("name") or "")
            for nested in tool.get("tools") or []:
                if not isinstance(nested, dict):
                    continue
                nested_name = nested.get("name") or nested.get("function", {}).get("name")
                if nested_name:
                    key = f"{namespace}.{nested_name}" if namespace else str(nested_name)
                    index[key] = (str(nested.get("type") or "function"), namespace or None)
            continue
        name = tool.get("name") or tool.get("function", {}).get("name")
        if name:
            index[str(name)] = (tool_type, None)
    return index


def tool_kind_for_call(name: str, namespace: str | None, tools: Any) -> tuple[str, str | None, str]:
    index = tool_kind_index(tools)
    if namespace:
        key = f"{namespace}.{name}"
        kind, resolved_namespace = index.get(key, ("function", namespace))
        return kind, resolved_namespace, name
    if name in index:
        kind, resolved_namespace = index[name]
        if resolved_namespace and "." in name:
            return kind, resolved_namespace, name.split(".", 1)[1]
        return kind, resolved_namespace, name
    if "." in name:
        maybe_namespace, maybe_name = name.split(".", 1)
        kind, resolved_namespace = index.get(name, ("function", maybe_namespace))
        return kind, resolved_namespace, maybe_name
    return "function", None, name


def resolve_tool_call_name(raw_name: str, namespace: str | None, tools: Any) -> tuple[str | None, str | None]:
    name = raw_name.strip().strip("`'\"")
    lowered_name = name.lower()
    available_by_lower = {tool_name.lower(): tool_name for tool_name in available_tool_names(tools)}
    if namespace:
        lookup_name = f"{namespace}.{name}"
        if has_tool(tools, lookup_name):
            return name, namespace
        canonical_lookup = available_by_lower.get(lookup_name.lower())
        if canonical_lookup and "." in canonical_lookup:
            canonical_namespace, canonical_name = canonical_lookup.split(".", 1)
            return canonical_name, canonical_namespace
    if has_tool(tools, name):
        return name, namespace
    canonical_name = available_by_lower.get(lowered_name)
    if canonical_name:
        if "." in canonical_name:
            canonical_namespace, canonical_leaf = canonical_name.split(".", 1)
            return canonical_leaf, canonical_namespace
        return canonical_name, namespace
    if "." in name and has_tool(tools, name):
        maybe_namespace, maybe_name = name.split(".", 1)
        return maybe_name, maybe_namespace
    if lowered_name in {"shell", "shell_command", "shellcommand", "container.exec", "local_shell", "localshell"}:
        shell_tool = preferred_shell_tool_name(tools)
        if shell_tool:
            return shell_tool, None
    aliases = {
        "functions.shell": "shell",
        "functions.shell_command": "shell_command",
        "functions.shellcommand": "shell_command",
        "functions.apply_patch": "apply_patch",
        "functions.applypatch": "apply_patch",
        "applypatch": "apply_patch",
        "apply-patch": "apply_patch",
        "updateplan": "update_plan",
        "update-plan": "update_plan",
        "multi_tool_use.parallel": "multi_tool_use.parallel",
    }
    alias = aliases.get(lowered_name)
    if alias:
        if alias in {"shell", "shell_command", "container.exec"}:
            shell_tool = preferred_shell_tool_name(tools)
            if shell_tool:
                return shell_tool, None
        if has_tool(tools, alias):
            return alias, None
    return None, None


def strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    if len(lines) >= 2 and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return stripped


def parse_sana_tool_calls(text: str, tools: Any) -> list[ParsedToolCall]:
    calls: list[ParsedToolCall] = []
    pattern = re.compile(
        r"<(?P<tag>tool_call|custom_tool_call)\b(?P<attrs>[^>]*)>(?P<body>.*?)</(?P=tag)>",
        re.IGNORECASE | re.DOTALL,
    )
    for match in pattern.finditer(text):
        attrs = parse_tool_attributes(match.group("attrs"))
        raw_name = (attrs.get("name") or attrs.get("tool") or "").strip()
        if not raw_name:
            continue
        namespace = (attrs.get("namespace") or "").strip() or None
        resolved_name, resolved_namespace = resolve_tool_call_name(raw_name, namespace, tools)
        if not resolved_name:
            debug_log("ignored unknown sana tool call", {"name": raw_name, "namespace": namespace})
            continue
        kind, namespace, name = tool_kind_for_call(resolved_name, resolved_namespace, tools)
        if match.group("tag").lower() == "custom_tool_call" or kind == "custom":
            kind = "custom"
        arguments = strip_code_fence(match.group("body"))
        calls.append(
            ParsedToolCall(
                name=name,
                namespace=namespace,
                arguments=arguments,
                kind=kind,
                call_id=openai_id("call"),
                item_id=openai_id("ctc" if kind == "custom" else "fc"),
            )
        )
    return calls


def json_values_from_text(text: str) -> list[Any]:
    candidates: list[str] = []
    candidates.extend(extract_fenced_blocks(text))
    stripped = text.strip()
    if stripped.startswith(("{", "[")):
        candidates.append(stripped)
    candidates.extend(extract_balanced_json_snippets(text))
    values: list[Any] = []
    seen: set[str] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            values.append(json.loads(candidate))
        except json.JSONDecodeError:
            continue
    return values


def extract_balanced_json_snippets(text: str, limit: int = 20) -> list[str]:
    snippets: list[str] = []
    length = len(text)
    for start, char in enumerate(text):
        if char not in "{[":
            continue
        stack = [char]
        in_string = False
        escape = False
        quote = ""
        index = start + 1
        while index < length:
            current = text[index]
            if in_string:
                if escape:
                    escape = False
                elif current == "\\":
                    escape = True
                elif current == quote:
                    in_string = False
                index += 1
                continue
            if current in {"\"", "'"}:
                in_string = True
                quote = current
            elif current in "{[":
                stack.append(current)
            elif current in "}]":
                if not stack:
                    break
                opener = stack[-1]
                if (opener == "{" and current != "}") or (opener == "[" and current != "]"):
                    break
                stack.pop()
                if not stack:
                    snippets.append(text[start : index + 1].strip())
                    if len(snippets) >= limit:
                        return snippets
                    break
            index += 1
    return snippets


def parse_json_tool_call_value(value: Any, tools: Any) -> list[ParsedToolCall]:
    if isinstance(value, list):
        calls: list[ParsedToolCall] = []
        for item in value:
            calls.extend(parse_json_tool_call_value(item, tools))
        return calls
    if not isinstance(value, dict):
        return []

    nested = (
        value.get("tool_call")
        or value.get("tool_calls")
        or value.get("toolCall")
        or value.get("toolCalls")
        or value.get("function_call")
        or value.get("function_calls")
        or value.get("functionCall")
        or value.get("functionCalls")
        or value.get("tool_invocation")
        or value.get("tool_invocations")
        or value.get("toolInvocation")
        or value.get("toolInvocations")
        or value.get("call")
        or value.get("calls")
        or value.get("output")
        or value.get("items")
        or value.get("message")
        or value.get("choice")
        or value.get("choices")
    )
    if isinstance(nested, (dict, list)):
        return parse_json_tool_call_value(nested, tools)

    value_type = str(value.get("type") or "")
    raw_name = value.get("name") or value.get("tool") or value.get("function")
    if isinstance(raw_name, dict):
        raw_name = raw_name.get("name")
    if not raw_name and value_type in {"function_call", "custom_tool_call"}:
        raw_name = value.get("function", {}).get("name") if isinstance(value.get("function"), dict) else None
    if not raw_name:
        calls: list[ParsedToolCall] = []
        for child in value.values():
            if isinstance(child, (dict, list)):
                calls.extend(parse_json_tool_call_value(child, tools))
        return calls

    namespace = value.get("namespace")
    namespace = str(namespace) if namespace else None
    resolved_name, resolved_namespace = resolve_tool_call_name(str(raw_name), namespace, tools)
    if not resolved_name:
        calls: list[ParsedToolCall] = []
        for child in value.values():
            if isinstance(child, (dict, list)):
                calls.extend(parse_json_tool_call_value(child, tools))
        return calls

    kind, namespace, name = tool_kind_for_call(resolved_name, resolved_namespace, tools)
    if value_type == "custom_tool_call" or kind == "custom":
        kind = "custom"

    function_value = value.get("function") if isinstance(value.get("function"), dict) else {}
    arguments = {}
    for key in ("arguments", "input", "args", "parameters"):
        if key in value:
            arguments = value.get(key)
            break
    else:
        if isinstance(function_value, dict) and "arguments" in function_value:
            arguments = function_value.get("arguments")
    if isinstance(arguments, str):
        arguments_text = strip_code_fence(arguments)
    else:
        arguments_text = json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))

    raw_call_id = value.get("call_id") or value.get("callId") or value.get("tool_call_id") or value.get("toolCallId")
    raw_item_id = value.get("id") or value.get("item_id") or value.get("itemId")
    call_id = str(raw_call_id or raw_item_id or openai_id("call"))
    item_id = str(raw_item_id or openai_id("ctc" if kind == "custom" else "fc"))

    return [
        ParsedToolCall(
            name=name,
            namespace=namespace,
            arguments=arguments_text,
            kind=kind,
            call_id=call_id,
            item_id=item_id,
        )
    ]


def parse_json_sana_tool_calls(text: str, tools: Any) -> list[ParsedToolCall]:
    calls: list[ParsedToolCall] = []
    for value in json_values_from_text(text):
        calls.extend(parse_json_tool_call_value(value, tools))
    return dedupe_tool_calls(calls)


def dedupe_tool_calls(calls: list[ParsedToolCall]) -> list[ParsedToolCall]:
    unique: list[ParsedToolCall] = []
    seen: set[tuple[str | None, str, str, str]] = set()
    for call in calls:
        key = (call.namespace, call.name, call.kind, call.arguments)
        if key in seen:
            continue
        seen.add(key)
        unique.append(call)
    return unique


def event_payload_dict(event: Any) -> dict[str, Any]:
    if not isinstance(event, dict):
        return {}
    data = event.get("data")
    if isinstance(data, dict):
        return data
    if isinstance(data, str):
        try:
            parsed = json.loads(data)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
    return event


def parse_responses_stream_tool_calls(events: list[Any] | None, tools: Any) -> list[ParsedToolCall]:
    if not events:
        return []
    states: dict[str, dict[str, Any]] = {}

    def state_for(payload: dict[str, Any], item: dict[str, Any] | None = None) -> dict[str, Any]:
        item = item or {}
        key = str(
            payload.get("item_id")
            or payload.get("itemId")
            or payload.get("call_id")
            or payload.get("callId")
            or item.get("id")
            or item.get("call_id")
            or item.get("callId")
            or openai_id("fc")
        )
        state = states.setdefault(key, {"item_id": key, "arguments_parts": [], "input_parts": []})
        return state

    for event in events:
        payload = event_payload_dict(event)
        if not payload:
            continue
        kind = str(payload.get("type") or payload.get("event") or "")
        item = payload.get("item") if isinstance(payload.get("item"), dict) else None
        if kind in {"response.output_item.added", "response.output_item.done"} and item:
            item_type = str(item.get("type") or "")
            if item_type not in {"function_call", "custom_tool_call"}:
                continue
            state = state_for(payload, item)
            state["type"] = item_type
            for key in ("id", "call_id", "callId", "name", "namespace", "arguments", "input"):
                if key in item and item.get(key) is not None:
                    state[key] = item.get(key)
            continue
        if kind in {"response.function_call_arguments.delta", "response.function_call_arguments.done"}:
            state = state_for(payload)
            state["type"] = "function_call"
            if payload.get("delta") is not None:
                state["arguments_parts"].append(str(payload.get("delta") or ""))
            if payload.get("arguments") is not None:
                state["arguments"] = payload.get("arguments")
            continue
        if kind in {"response.custom_tool_call_input.delta", "response.custom_tool_call_input.done"}:
            state = state_for(payload)
            state["type"] = "custom_tool_call"
            if payload.get("delta") is not None:
                state["input_parts"].append(str(payload.get("delta") or ""))
            if payload.get("input") is not None:
                state["input"] = payload.get("input")

    calls: list[ParsedToolCall] = []
    for state in states.values():
        raw_name = state.get("name")
        if not raw_name:
            continue
        namespace = str(state.get("namespace")) if state.get("namespace") else None
        resolved_name, resolved_namespace = resolve_tool_call_name(str(raw_name), namespace, tools)
        if not resolved_name:
            continue
        kind, namespace, name = tool_kind_for_call(resolved_name, resolved_namespace, tools)
        if state.get("type") == "custom_tool_call" or kind == "custom":
            kind = "custom"
        raw_arguments = state.get("input") if kind == "custom" else state.get("arguments")
        parts_key = "input_parts" if kind == "custom" else "arguments_parts"
        parts_text = "".join(str(part) for part in state.get(parts_key, []))
        if raw_arguments is None or (raw_arguments == "" and parts_text):
            raw_arguments = parts_text
        if raw_arguments is None:
            raw_arguments = ""
        if not isinstance(raw_arguments, str):
            arguments = json.dumps(raw_arguments, ensure_ascii=False, separators=(",", ":"))
        else:
            arguments = strip_code_fence(raw_arguments)
        call_id = str(state.get("call_id") or state.get("callId") or state.get("item_id") or openai_id("call"))
        item_id = str(state.get("id") or state.get("item_id") or openai_id("ctc" if kind == "custom" else "fc"))
        calls.append(
            ParsedToolCall(
                name=name,
                namespace=namespace,
                arguments=arguments,
                kind=kind,
                call_id=call_id,
                item_id=item_id,
            )
        )
    return calls


def parse_sana_event_tool_calls(value: Any, tools: Any, *, depth: int = 0) -> list[ParsedToolCall]:
    if depth > 8:
        return []
    calls = parse_json_tool_call_value(value, tools)
    if calls:
        return calls
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        calls = parse_sana_tool_calls(text, tools)
        if calls:
            return calls
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return []
        return parse_sana_event_tool_calls(parsed, tools, depth=depth + 1)
    if isinstance(value, dict):
        found: list[ParsedToolCall] = []
        for child in value.values():
            found.extend(parse_sana_event_tool_calls(child, tools, depth=depth + 1))
        return found
    if isinstance(value, list):
        found: list[ParsedToolCall] = []
        for child in value:
            found.extend(parse_sana_event_tool_calls(child, tools, depth=depth + 1))
        return found
    return []


def parse_sana_result_tool_calls(result: SanaResult, tools: Any) -> list[ParsedToolCall]:
    calls = parse_sana_tool_calls(result.text, tools)
    if not calls:
        calls = parse_json_sana_tool_calls(result.text, tools)
    if calls:
        return calls
    calls = parse_responses_stream_tool_calls(result.tool_call_events, tools)
    if calls:
        return calls
    for event in result.tool_call_events or []:
        calls.extend(parse_sana_event_tool_calls(event, tools))
    return dedupe_tool_calls(calls)


def has_tool(tools: Any, name: str) -> bool:
    if not isinstance(tools, list):
        return False
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        tool_type = str(tool.get("type") or "function")
        tool_name = tool.get("name") or tool.get("function", {}).get("name")
        if tool_name == name:
            return True
        if tool_type == "namespace":
            namespace = str(tool.get("name") or "")
            for nested in tool.get("tools") or []:
                if not isinstance(nested, dict):
                    continue
                nested_name = nested.get("name") or nested.get("function", {}).get("name")
                if nested_name == name or f"{namespace}.{nested_name}" == name:
                    return True
    return False


def available_tool_names(tools: Any) -> list[str]:
    names: list[str] = []
    if not isinstance(tools, list):
        return names
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        tool_type = str(tool.get("type") or "function")
        tool_name = tool.get("name") or tool.get("function", {}).get("name")
        if isinstance(tool_name, str) and tool_name:
            names.append(tool_name)
        if tool_type == "namespace":
            namespace = str(tool.get("name") or "")
            for nested in tool.get("tools") or []:
                if not isinstance(nested, dict):
                    continue
                nested_name = nested.get("name") or nested.get("function", {}).get("name")
                if isinstance(nested_name, str) and nested_name:
                    names.append(f"{namespace}.{nested_name}" if namespace else nested_name)
    return names


def preferred_shell_tool_name(tools: Any) -> str | None:
    for name in ("shell_command", "shell", "container.exec"):
        if has_tool(tools, name):
            return name
    return None


def shell_tool_arguments(tool_name: str, command: str) -> str:
    if tool_name == "shell_command":
        return json.dumps({"command": command}, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(
        {"command": ["powershell.exe", "-NoProfile", "-Command", command]},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def tool_type_by_name(tools: Any, name: str) -> str | None:
    if not isinstance(tools, list):
        return None
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        tool_type = str(tool.get("type") or "function")
        tool_name = tool.get("name") or tool.get("function", {}).get("name")
        if tool_name == name:
            return tool_type
        if tool_type == "namespace":
            namespace = str(tool.get("name") or "")
            for nested in tool.get("tools") or []:
                if not isinstance(nested, dict):
                    continue
                nested_name = nested.get("name") or nested.get("function", {}).get("name")
                if nested_name == name or f"{namespace}.{nested_name}" == name:
                    return str(nested.get("type") or "function")
    return None


def codex_tool_adaptation_for_prompt(tools: Any) -> str:
    names = available_tool_names(tools)
    if not names:
        return ""
    lines = ["Codex CLI tool adaptation for this turn:"]
    shell_tool = preferred_shell_tool_name(tools)
    apply_patch_type = tool_type_by_name(tools, "apply_patch")
    if shell_tool:
        if shell_tool == "shell_command":
            lines.append(
                '- Shell syntax: <tool_call name="shell_command">{"command":"PowerShell command","workdir":"d:\\\\sana","timeout_ms":100000}</tool_call>'
            )
        else:
            lines.append(
                f'- Shell syntax: <tool_call name="{shell_tool}">{{"command":["powershell.exe","-NoProfile","-Command","PowerShell command"],"workdir":"d:\\\\sana","timeout_ms":100000}}</tool_call>'
            )
        lines.append(
            "- For file edits through shell, write files directly with PowerShell, then run a verification command in the same or next tool call."
        )
        lines.append("- Successful write commands should print WROTE_FILE:<path> and VERIFY_OK so the proxy can summarize completion.")
    if apply_patch_type:
        if apply_patch_type == "custom":
            lines.append(
                '- apply_patch is available as a freeform custom tool: <custom_tool_call name="apply_patch">*** Begin Patch\\n...\\n*** End Patch</custom_tool_call>'
            )
        else:
            lines.append(
                '- apply_patch is available as a function tool: <tool_call name="apply_patch">{"patch":"*** Begin Patch\\n...\\n*** End Patch"}</tool_call>'
            )
        lines.append("- Prefer apply_patch for focused file edits; use shell for generated files, broad scripted edits, and verification.")
    elif shell_tool:
        lines.append("- apply_patch is NOT listed this turn. Do not emit apply_patch. Use the listed shell tool for all file edits.")
    if has_tool(tools, "update_plan"):
        lines.append("- update_plan is only for progress tracking; it does not inspect, edit, run, or verify files.")
    if any(has_tool(tools, name) for name in ("spawn_agent", "send_input", "resume_agent", "wait_agent", "close_agent")):
        lines.append("- Delegation tools are optional and should not replace shell/apply_patch for direct file work.")
    lines.append("- Never answer implementation requests with copy/save instructions when a shell or apply_patch tool is listed.")
    return "\n".join(lines)


def fallback_tool_call_enabled() -> bool:
    return parse_bool(os.environ.get("SANA2API_TOOL_FALLBACK"), default=True)


def project_analysis_fallback_enabled() -> bool:
    return parse_bool(os.environ.get("SANA2API_PROJECT_ANALYSIS_FALLBACK"), default=True)


def agentic_task_fallback_enabled() -> bool:
    return parse_bool(os.environ.get("SANA2API_AGENTIC_TASK_FALLBACK"), default=True)


def extract_fenced_blocks(text: str) -> list[str]:
    return [
        match.group("body").strip()
        for match in re.finditer(r"```(?:json|jsonc|python|py|powershell|pwsh|sh|bash|cmd)?\s*(?P<body>.*?)```", text, re.IGNORECASE | re.DOTALL)
        if match.group("body").strip()
    ]


def extract_suggested_shell_command(text: str) -> str | None:
    candidates: list[str] = []
    candidates.extend(extract_fenced_blocks(text))
    for raw_line in text.splitlines():
        line = raw_line.strip().strip("`").strip()
        if not line or line.startswith(("-", "*", ">", "#")):
            continue
        candidates.append(line)

    safe_prefixes = (
        "Get-ChildItem",
        "Get-Content",
        "Get-Location",
        "Resolve-Path",
        "Test-Path",
        "Select-String",
        "ls",
        "dir",
        "pwd",
        "type",
        "cat",
        "rg",
    )
    for candidate in candidates:
        command = " ; ".join(part.strip() for part in candidate.splitlines() if part.strip())
        command = command.strip()
        if not command:
            continue
        first_token = command.split(None, 1)[0] if command.split() else ""
        if first_token in safe_prefixes:
            return command
    return None


def fallback_sana_tool_calls(text: str, tools: Any) -> list[ParsedToolCall]:
    shell_tool = preferred_shell_tool_name(tools)
    if not fallback_tool_call_enabled() or not shell_tool:
        return []
    command = extract_suggested_shell_command(text)
    if not command:
        return []
    return [
        ParsedToolCall(
            name=shell_tool,
            namespace=None,
            arguments=shell_tool_arguments(shell_tool, command),
            kind="function",
            call_id=openai_id("call"),
            item_id=openai_id("fc"),
        )
    ]


def shell_call_command_text(call: ParsedToolCall) -> str:
    full_name = f"{call.namespace}.{call.name}" if call.namespace else call.name
    if call.kind != "function" or full_name not in {"shell", "shell_command", "container.exec"}:
        return ""
    parsed = try_parse_json_object(call.arguments)
    command = parsed.get("command")
    if isinstance(command, list):
        return " ".join(str(part) for part in command)
    if command is None:
        return call.arguments
    return str(command)


def looks_like_setup_only_shell_command(command: str) -> bool:
    normalized = normalize_text_for_match(command)
    if not normalized:
        return False
    setup_markers = (
        "new-item",
        "mkdir",
        "md ",
        "create directory",
        "\u521b\u5efa\u76ee\u5f55",
    )
    write_or_verify_markers = (
        "set-content",
        "add-content",
        "out-file",
        "writealltext",
        "write-output 'wrote_file",
        "npm ",
        "node ",
        "python ",
        "invoke-restmethod",
        "test-path",
        "get-content",
        "copy-item",
        "move-item",
    )
    return any(marker in normalized for marker in setup_markers) and not any(
        marker in normalized for marker in write_or_verify_markers
    )


def should_retry_setup_only_tool_calls(body: dict[str, Any], text: str, prompt: str | None = None) -> bool:
    if sana_first_protocol_only_retry_enabled():
        return False
    if not agentic_task_fallback_enabled():
        return False
    user_text = prompt or latest_user_text_from_request(body) or ""
    if not looks_like_agentic_execution_request(user_text):
        return False
    input_value = request_input_value(body)
    if not isinstance(input_value, list) or not find_latest_tool_exchange_text(input_value):
        return False
    calls = parse_sana_tool_calls(text, body.get("tools"))
    if not calls:
        calls = parse_json_sana_tool_calls(text, body.get("tools"))
    if not calls:
        return False
    shell_commands = [shell_call_command_text(call) for call in calls]
    shell_commands = [command for command in shell_commands if command]
    if not shell_commands:
        return False
    return all(looks_like_setup_only_shell_command(command) for command in shell_commands)


def retry_prompt_for_setup_only_tool_calls(original_prompt: str) -> str:
    correction = (
        "Codex tool-call granularity correction for this same turn:\n"
        "Your previous draft only made setup-only progress, such as creating directories.\n"
        "For Codex CLI, do not make the user wait for many tiny model/tool rounds.\n"
        "Use the executed workspace inspection result below as context, then emit a batch implementation tool call.\n"
        "The next tool call should create directories, write the required files, and run a lightweight verification when safe.\n"
        "Use Windows PowerShell syntax only. Emit only tool-call tags, no prose.\n"
    )
    return f"{correction}\n\nRetry context:\n{original_prompt}"


def result_has_tool_calls(result: SanaResult, tools: Any) -> bool:
    return bool(parse_sana_result_tool_calls(result, tools))


def is_empty_tool_call_finish(body: dict[str, Any], result: SanaResult, prompt: str | None = None) -> bool:
    if not agentic_task_fallback_enabled():
        return False
    if str(result.finish_reason or "").lower() not in {"tool-calls", "tool_calls", "tool-call", "tool_call"}:
        return False
    if result_has_tool_calls(result, body.get("tools")):
        return False
    user_text = prompt or latest_user_text_from_request(body) or ""
    if not looks_like_agentic_execution_request(user_text):
        return False
    return True


def should_retry_empty_tool_call_finish(body: dict[str, Any], result: SanaResult, prompt: str | None = None) -> bool:
    if not parse_bool(os.environ.get("SANA2API_RETRY_EMPTY_TOOL_CALL_FINISH"), default=True):
        return False
    return is_empty_tool_call_finish(body, result, prompt)


def retry_prompt_for_empty_tool_call_finish(original_prompt: str) -> str:
    correction = (
        "Codex tool-call protocol correction for this same turn:\n"
        "Your previous Sana response ended with a tool-calls finish reason but no parseable client tool call was emitted.\n"
        "Do not use Sana-only/internal tools such as update-doc-tool or document tools.\n"
        "Codex CLI can only execute the client tools listed in the prompt when the response contains explicit tool-call tags.\n"
        "Retry now and emit exactly one or more parseable client tool calls, with no prose and no hidden/internal tool calls.\n"
        "Use the listed client tool names and schemas exactly.\n"
        "For implementation tasks, batch create/edit/verify work into practical Windows PowerShell tool calls.\n"
    )
    return f"{correction}\n\nRetry context:\n{original_prompt}"


def result_looks_like_malformed_tool_protocol(result: SanaResult, tools: Any) -> bool:
    if parse_sana_result_tool_calls(result, tools):
        return False
    if str(result.finish_reason or "").lower() in {"tool-calls", "tool_calls", "tool-call", "tool_call"}:
        return True
    compact = re.sub(r"\s+", "", str(result.text or "").lower())
    protocol_markers = (
        "<tool_call",
        "</tool_call",
        "<custom_tool_call",
        "</custom_tool_call",
        '"type":"function_call"',
        '"type":"custom_tool_call"',
        '"function_call"',
        '"tool_calls"',
        "response.function_call",
        "response.custom_tool_call",
    )
    return any(marker in compact for marker in protocol_markers)


def should_retry_minimal_continuation_protocol(
    body: dict[str, Any],
    result: SanaResult,
    prompt: str | None = None,
) -> bool:
    if sana_first_protocol_only_retry_enabled():
        return False
    if continuation_protocol_mode() != "auto":
        return False
    if not prompt or CONTINUATION_PROTOCOL_UNCHANGED_MARKER not in prompt:
        return False
    if parse_sana_result_tool_calls(result, body.get("tools")):
        return False
    user_text = latest_user_text_from_request(body) or ""
    if looks_like_agentic_execution_request(user_text):
        return True
    normalized_reply = normalize_text_for_match(result.text)
    if looks_like_planned_file_read(result.text):
        return True
    return any(pattern in normalized_reply for pattern in NO_TOOL_ACCESS_PATTERNS)


def retry_prompt_for_minimal_continuation_protocol(body: dict[str, Any], original_prompt: str) -> str:
    detailed_context = detailed_light_context_for_prompt(body)
    correction = (
        "Codex tool-call protocol correction for this same turn:\n"
        "The earlier continuation reminder was intentionally minimal, but this task appears to need executable client tools.\n"
        "Use the detailed client tool protocol and schemas below. "
        "If more local information, edits, commands, or verification are needed, emit only parseable tool-call tags with no prose.\n"
    )
    if detailed_context:
        correction = f"{correction}\n\nDetailed client tool protocol:\n{detailed_context}"
    return f"{correction}\n\nRetry context:\n{original_prompt}"


def should_retry_minimal_tool_result_context(
    body: dict[str, Any],
    result: SanaResult,
    prompt: str | None = None,
) -> bool:
    if sana_first_protocol_only_retry_enabled():
        return False
    if tool_result_context_mode() != "auto":
        return False
    if not prompt or TOOL_RESULT_CONTEXT_MARKER not in prompt:
        return False
    if parse_sana_result_tool_calls(result, body.get("tools")):
        return False
    if should_retry_after_tool_result(body, result.text, prompt):
        return True
    user_text = latest_user_text_from_request(body) or ""
    normalized_reply = normalize_text_for_match(result.text)
    return looks_like_agentic_execution_request(user_text) and any(
        pattern in normalized_reply for pattern in NO_TOOL_ACCESS_PATTERNS
    )


def retry_prompt_for_minimal_tool_result_context(body: dict[str, Any], original_prompt: str) -> str:
    detailed_context = detailed_tool_result_context_for_prompt(body)
    correction = (
        "Tool-result handling correction for this same turn:\n"
        "The previous prompt used a short tool-result reminder, but this turn appears to need stricter continuation rules.\n"
        "Use the detailed tool-result protocol below. Treat the executed tool output as authoritative. "
        "If more work is needed, emit only parseable client tool-call tags.\n"
    )
    if detailed_context:
        correction = f"{correction}\n\nDetailed tool-result protocol:\n{detailed_context}"
    return f"{correction}\n\nRetry context:\n{original_prompt}"


def should_retry_sana_first_missing_tool_call(
    body: dict[str, Any],
    result: SanaResult,
    prompt: str | None = None,
) -> bool:
    if not sana_first_tool_decision_enabled():
        return False
    if sana_first_retry_mode() == "off":
        return False
    if not body.get("tools"):
        return False
    if parse_sana_result_tool_calls(result, body.get("tools")):
        return False
    if sana_first_retry_mode() == "protocol_only":
        return result_looks_like_malformed_tool_protocol(result, body.get("tools"))
    if str(result.finish_reason or "").lower() in {"tool-calls", "tool_calls", "tool-call", "tool_call"}:
        return True
    user_text = latest_user_text_from_request(body) or ""
    if windows_path_mentions(user_text):
        return True
    if looks_like_agentic_execution_request(user_text):
        return True
    if looks_like_planned_file_read(result.text):
        return True
    normalized_reply = normalize_text_for_match(result.text)
    return any(pattern in normalized_reply for pattern in NO_TOOL_ACCESS_PATTERNS)


def retry_prompt_for_sana_first_missing_tool_call(body: dict[str, Any], original_prompt: str) -> str:
    details = detailed_light_context_for_prompt(body)
    correction = (
        "Tool-decision correction for this same turn:\n"
        "Decide the next action yourself from the user request and facts. "
        "If local inspection, file edits, commands, or verification are needed, return only explicit Codex CLI tool-call tags. "
        "Do not answer with a plan, manual instructions, or a claim that local tools are unavailable when client tools are listed.\n"
    )
    if details:
        correction = f"{correction}\n\nDetailed client tool protocol:\n{details}"
    return f"{correction}\n\nRetry context:\n{original_prompt}"


NO_TOOL_ACCESS_PATTERNS = (
    "i don't have access to a shell tool",
    "i do not have access to a shell tool",
    "don't have access to a shell tool",
    "do not have access to a shell tool",
    "cannot access a shell tool",
    "can't access a shell tool",
    "i don't have shell access",
    "i do not have shell access",
    "i can't access local files",
    "i cannot access local files",
    "i don't have direct access",
    "i cannot directly read",
    "i can't directly read",
    "无法访问本地",
    "无法直接访问",
    "不能直接访问",
    "没有 shell 权限",
    "没有直接访问",
    "沙箱无法访问",
    "隔离环境",
)


WINDOWS_PATH_PATTERN = re.compile(r"[A-Za-z]:\\[^\r\n\"'<>|?*]*")
def normalize_text_for_match(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def strip_sana_artifacts(text: str) -> str:
    cleaned = re.sub(r"<sana-img\b[^>]*>.*?</sana-img>", "", str(text or ""), flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<sana-[a-z0-9_-]+\b[^>]*(?:/>|>.*?</sana-[a-z0-9_-]+>)", "", cleaned, flags=re.IGNORECASE | re.DOTALL)
    return cleaned


def extract_windows_path_candidate(text: str) -> str | None:
    match = WINDOWS_PATH_PATTERN.search(text)
    if not match:
        return None
    return clean_windows_path_candidate(match.group(0))


def clean_windows_path_candidate(path: str | None) -> str | None:
    if not path:
        return None
    cleaned = path.strip().strip("`'\"").rstrip(" \t,`'\"，。；;:：、)]}）】")
    match = re.match(
        r"(?P<path>.+?\.[A-Za-z0-9]{1,12})(?=$|[^A-Za-z0-9_.\\/\-:]).*",
        cleaned,
        re.IGNORECASE,
    )
    if match:
        cleaned = match.group("path")
    return cleaned or None


def windows_path_looks_like_file(path: str | None) -> bool:
    if not path:
        return False
    suffix = Path(path.replace("\\", "/")).suffix.lstrip(".")
    return bool(re.fullmatch(r"[A-Za-z0-9]{1,12}", suffix or ""))


def workspace_target_from_user_path(path: str | None) -> str | None:
    cleaned = sanitize_creation_path_candidate(path)
    if not cleaned:
        return None
    if windows_path_looks_like_file(cleaned):
        parent = str(Path(cleaned).parent)
        return parent if parent and parent != "." else None
    return cleaned


def windows_path_mentions(text: str | None) -> list[dict[str, str]]:
    mentions: list[dict[str, str]] = []
    if not text:
        return mentions
    for match in WINDOWS_PATH_PATTERN.finditer(text):
        raw = match.group(0).strip()
        cleaned = clean_windows_path_candidate(raw) or raw
        item = {"raw": raw, "path": cleaned}
        if raw != cleaned and raw.startswith(cleaned):
            trailing = raw[len(cleaned) :].strip()
            if trailing:
                item["trailing_text"] = trailing
        if windows_path_looks_like_file(cleaned):
            parent = str(Path(cleaned).parent)
            if parent and parent != ".":
                item["containing_directory"] = parent
        mentions.append(item)
    return mentions


def request_facts_for_prompt(user_text: str | None) -> str:
    mentions = windows_path_mentions(user_text)
    if not mentions:
        return ""
    lines = [
        "Request facts parsed by the proxy for disambiguation only:",
        "Use these as factual hints, not as a substitute for deciding the next tool call yourself.",
    ]
    for index, mention in enumerate(mentions[:5], start=1):
        lines.append(f"{index}. Windows path candidate: {mention['path']}")
        if mention.get("containing_directory"):
            lines.append(f"   Containing directory: {mention['containing_directory']}")
        if mention.get("trailing_text"):
            lines.append(f"   Text after the path, not part of the path: {mention['trailing_text']}")
    return "\n".join(lines)


def sanitize_creation_path_candidate(path: str | None) -> str | None:
    if not path:
        return None
    cleaned = clean_windows_path_candidate(path) or path
    for marker in (
        "\u76ee\u5f55",
        "\u6587\u4ef6\u5939",
        "\u4e0b",
        "\u521b\u5efa",
        "\u751f\u6210",
        "\u65b0\u5efa",
        "\u642d\u5efa",
        "\u505a",
        "\u5b9e\u73b0",
        "\u8981\u6709",
    ):
        if marker in cleaned:
            cleaned = cleaned.split(marker, 1)[0]
    cleaned = clean_windows_path_candidate(cleaned) or cleaned
    return cleaned.rstrip(" \t,，。；;") or None


def extract_windows_path(text: str) -> str | None:
    match = WINDOWS_PATH_PATTERN.search(text)
    if not match:
        return None
    path = clean_windows_path_candidate(match.group(0)) or match.group(0).strip()
    path = path.rstrip(" \t,，.。;；:：!！?？)]}）】》")
    if Path(path).exists():
        return path
    probe = path
    while len(probe) > 3:
        probe = probe[:-1].rstrip(" \t,，.。;；:：!！?？)]}）】》")
        if Path(probe).exists():
            return probe
    return path


def shell_path_literal(path: str) -> str:
    return powershell_single_quote(path)


PROJECT_ANALYSIS_FILE_CANDIDATES: tuple[tuple[str, int], ...] = (
    ("README.md", 120),
    ("pyproject.toml", 80),
    ("requirements.txt", 80),
    ("package.json", 80),
    ("main.py", 80),
    ("app.py", 80),
    ("server.py", 100),
    ("sana_chat_interactive.py", 100),
    ("sana_chat_replay.py", 80),
    ("sana2api\\README.md", 140),
    ("sana2api\\server.py", 120),
)


def project_analysis_command_for_path(path_expr: str) -> str:
    file_items = "@(" + ",".join(
        f"@{{Path='{relative_path}';Lines={line_limit}}}"
        for relative_path, line_limit in PROJECT_ANALYSIS_FILE_CANDIDATES
    ) + ")"
    return (
        f"$target = {path_expr}; "
        "$resolved = Resolve-Path -LiteralPath $target -ErrorAction SilentlyContinue; "
        "Write-Output ('Target: ' + $resolved); "
        "Write-Output ''; "
        "Write-Output 'Top-level entries:'; "
        "Get-ChildItem -LiteralPath $target -Force | Select-Object Name, LastWriteTime, Length, Attributes | Format-Table -AutoSize; "
        "Write-Output ''; "
        "Write-Output 'Files:'; "
        "if (Get-Command rg -ErrorAction SilentlyContinue) { "
        "rg --files $target | Where-Object { $_ -notmatch '(^|[\\\\/])(\\.git|\\.venv|__pycache__|node_modules|target|dist|build)([\\\\/]|$)' } | Select-Object -First 200 "
        "} else { "
        "Get-ChildItem -LiteralPath $target -Recurse -File -ErrorAction SilentlyContinue | "
        "Where-Object { $_.FullName -notmatch '[\\\\/](\\.git|\\.venv|__pycache__|node_modules|target|dist|build)[\\\\/]' } | "
        "Select-Object -First 200 -ExpandProperty FullName "
        "}; "
        f"$files = {file_items}; "
        "foreach ($item in $files) { "
        "$path = Join-Path $target $item.Path; "
        "if (Test-Path -LiteralPath $path -PathType Leaf) { "
        "Write-Output ''; "
        "Write-Output ('--- ' + $item.Path + ' (first ' + $item.Lines + ' lines) ---'); "
        "Get-Content -LiteralPath $path -Encoding UTF8 | Select-Object -First $item.Lines "
        "} "
        "}"
    )


def local_workspace_inspection_command(user_text: str) -> str | None:
    if not project_analysis_fallback_enabled():
        return None
    normalized = normalize_text_for_match(user_text)
    project_markers = (
        "当前路径",
        "当前目录",
        "当前文件夹",
        "这个项目",
        "项目是干嘛",
        "项目干嘛",
        "项目怎么回事",
        "项目结构",
        "有什么文件",
        "有哪些文件",
        "什么文件",
        "目录下",
        "文件夹下",
        "分析一下",
        "分析项目",
        "分析目录",
        "分析路径",
        "current path",
        "current directory",
        "current folder",
        "this project",
        "project structure",
        "what this project",
        "analyze the project",
        "analyse the project",
        "analyze directory",
        "analyse directory",
        "what files",
        "list files",
    )
    if not any(marker in normalized for marker in project_markers):
        return None
    target_path = extract_windows_path(user_text)
    path_expr = shell_path_literal(target_path) if target_path else "'.'"
    return project_analysis_command_for_path(path_expr)


def looks_like_analysis_only_request(user_text: str | None) -> bool:
    normalized = normalize_text_for_match(user_text or "")
    if not normalized:
        return False
    execution_markers = (
        "\u751f\u6210",
        "\u521b\u5efa",
        "\u65b0\u5efa",
        "\u642d\u5efa",
        "\u5b9e\u73b0",
        "\u5f00\u53d1",
        "\u5199\u4e00\u4e2a",
        "\u505a\u4e00\u4e2a",
        "\u7f16\u5199",
        "\u4fee\u6539",
        "\u4fee\u590d",
        "\u9002\u914d",
        "\u6267\u884c",
        "\u5b8c\u6210",
        "create",
        "generate",
        "scaffold",
        "build",
        "implement",
        "write",
        "modify",
        "adapt",
        "fix",
    )
    if any(marker in normalized for marker in execution_markers):
        return False
    analysis_markers = (
        "\u68c0\u67e5",
        "\u5206\u6790",
        "\u770b\u770b",
        "\u67e5\u770b",
        "\u8bfb",
        "\u5217\u51fa",
        "\u6709\u54ea\u4e9b",
        "\u6709\u4ec0\u4e48",
        "\u662f\u5e72\u561b",
        "\u5e72\u561b\u7684",
        "\u4f5c\u7528",
        "\u7528\u9014",
        "\u89e3\u91ca",
        "check",
        "inspect",
        "analyze",
        "analyse",
        "read",
        "list",
        "explain",
        "purpose",
        "what",
    )
    target_markers = (
        "\u5f53\u524d\u76ee\u5f55",
        "\u76ee\u5f55",
        "\u6587\u4ef6\u5939",
        "\u9879\u76ee",
        "\u6587\u4ef6",
        "\u4ee3\u7801",
        "current directory",
        "directory",
        "folder",
        "project",
        "file",
        "files",
        "code",
    )
    return any(marker in normalized for marker in analysis_markers) and any(
        marker in normalized for marker in target_markers
    )


def looks_like_agentic_execution_request(user_text: str | None) -> bool:
    normalized = normalize_text_for_match(user_text or "")
    if not normalized:
        return False
    if looks_like_analysis_only_request(user_text):
        return False
    action_markers = (
        "\u5e2e\u6211",
        "\u751f\u6210",
        "\u521b\u5efa",
        "\u65b0\u5efa",
        "\u642d\u5efa",
        "\u5b9e\u73b0",
        "\u5f00\u53d1",
        "\u5199\u4e00\u4e2a",
        "\u505a\u4e00\u4e2a",
        "\u7f16\u5199",
        "\u4fee\u6539",
        "\u4fee\u590d",
        "\u68c0\u67e5",
        "\u9002\u914d",
        "\u6267\u884c",
        "\u5b8c\u6210",
        "create",
        "generate",
        "scaffold",
        "build",
        "implement",
        "write",
        "modify",
        "adapt",
        "fix",
    )
    target_markers = (
        "\u9879\u76ee",
        "\u7cfb\u7edf",
        "\u7ba1\u7406\u7cfb\u7edf",
        "\u524d\u7aef",
        "\u540e\u7aef",
        "\u524d\u540e\u7aef",
        "\u5168\u6808",
        "\u5de5\u5177",
        "\u811a\u672c",
        "\u4ee3\u7801",
        "\u6587\u4ef6",
        "\u574f",
        "\u62a5\u9519",
        "\u7f51\u7ad9",
        "\u5e94\u7528",
        "\u6e38\u620f",
        "\u63a5\u53e3",
        "\u529f\u80fd",
        "project",
        "system",
        "frontend",
        "front-end",
        "backend",
        "back-end",
        "fullstack",
        "full-stack",
        "app",
        "tool",
        "script",
        "code",
        "file",
        "website",
        "game",
        "api",
        "feature",
    )
    return any(marker in normalized for marker in action_markers) and any(
        marker in normalized for marker in target_markers
    )


def stepwise_agentic_complexity_score(user_text: str | None) -> int:
    normalized = normalize_text_for_match(user_text or "")
    if not normalized:
        return 0
    score = 0
    if len(normalized) >= stepwise_agentic_text_threshold():
        score += 2
    if extract_windows_path(user_text or ""):
        score += 2
    if "\n" in (user_text or "") or len(re.findall(r"[，,;；、]", normalized)) >= 3:
        score += 1
    complexity_markers = (
        "\u590d\u6742",
        "\u5927\u578b",
        "\u591a\u4e2a",
        "\u591a\u6587\u4ef6",
        "\u591a\u6a21\u5757",
        "\u91cd\u6784",
        "\u4f18\u5316",
        "\u6539\u9020",
        "\u62c6\u5206",
        "\u5168\u6808",
        "\u9879\u76ee",
        "\u7cfb\u7edf",
        "\u529f\u80fd",
        "\u6d41\u7a0b",
        "\u6280\u672f\u6808",
        "complex",
        "large",
        "multiple",
        "many",
        "refactor",
        "optimize",
        "rework",
        "split",
        "pipeline",
        "project",
        "system",
        "feature",
    )
    score += sum(1 for marker in complexity_markers if marker in normalized)
    return score


def should_use_stepwise_agentic_mode(body: dict[str, Any] | None, user_text: str | None) -> bool:
    if stepwise_agentic_mode() == "off":
        return False
    if not user_text or not looks_like_agentic_execution_request(user_text):
        return False
    if body is not None and input_items_of_type(body, "function_call", "custom_tool_call", "function_call_output", "custom_tool_call_output"):
        return False
    if clarification_message_for_request(user_text):
        return False
    if stepwise_agentic_mode() == "always":
        return True
    return stepwise_agentic_complexity_score(user_text) >= stepwise_agentic_score_threshold()


def request_mentions_concrete_domain(user_text: str | None) -> bool:
    normalized = normalize_text_for_match(user_text or "")
    if not normalized:
        return False
    if extract_windows_path(user_text or ""):
        return True
    generic_domain_words = {
        "\u5b8c\u6574",
        "\u5927\u578b",
        "\u590d\u6742",
        "\u7b80\u5355",
        "\u597d\u7528",
        "\u5389\u5bb3",
        "\u725b",
        "\u4e00\u4e2a",
        "\u8fd9\u4e2a",
        "\u90a3\u4e2a",
        "\u7cfb\u7edf",
        "\u9879\u76ee",
        "\u5e94\u7528",
    }
    for match in re.finditer(r"(?P<domain>[\u4e00-\u9fff]{2,})(?:\u7ba1\u7406)?\u7cfb\u7edf", normalized):
        domain = match.group("domain")
        if domain and domain not in generic_domain_words:
            return True
    for match in re.finditer(r"\b(?P<domain>[a-z][a-z0-9_-]{2,})\s+(?:management\s+)?(?:system|app|application|platform)\b", normalized):
        domain = match.group("domain")
        if domain not in {"complete", "large", "complex", "simple", "awesome", "great", "project"}:
            return True
    concrete_markers = (
        "\u5b66\u751f",
        "\u6210\u7ee9",
        "\u8003\u8bd5",
        "\u6559\u5e08",
        "\u8bfe\u7a0b",
        "\u5546\u54c1",
        "\u8ba2\u5355",
        "\u5e93\u5b58",
        "\u5ba2\u6237",
        "\u535a\u5ba2",
        "\u6587\u7ae0",
        "\u65b0\u95fb",
        "\u8d22\u52a1",
        "\u4eba\u4e8b",
        "\u5458\u5de5",
        "\u767b\u5f55",
        "\u6ce8\u518c",
        "\u6743\u9650",
        "\u804a\u5929",
        "\u6587\u4ef6\u4e0a\u4f20",
        "\u4efb\u52a1",
        "\u5f85\u529e",
        "\u65e5\u7a0b",
        "\u8bba\u575b",
        "\u5546\u57ce",
        "\u652f\u4ed8",
        "\u7edf\u8ba1",
        "\u53ef\u89c6\u5316",
        "\u8ba1\u7b97\u5668",
        "\u754c\u9762",
        "\u9875\u9762",
        "student",
        "grade",
        "course",
        "teacher",
        "product",
        "order",
        "inventory",
        "customer",
        "blog",
        "article",
        "news",
        "finance",
        "employee",
        "login",
        "auth",
        "chat",
        "upload",
        "todo",
        "task",
        "calendar",
        "forum",
        "shop",
        "payment",
        "dashboard",
        "analytics",
        "crm",
        "calculator",
        "ui",
        "interface",
        "page",
    )
    return any(marker in normalized for marker in concrete_markers)


def looks_like_too_vague_agentic_request(user_text: str | None) -> bool:
    normalized = normalize_text_for_match(user_text or "")
    if not looks_like_agentic_execution_request(user_text):
        return False
    if request_mentions_concrete_domain(user_text):
        return False
    vague_markers = (
        "\u5389\u5bb3",
        "\u725b",
        "\u968f\u4fbf",
        "\u597d\u7528",
        "\u5b8c\u6574",
        "\u5927\u578b",
        "\u4ec0\u4e48\u90fd\u884c",
        "\u968f\u4fbf\u505a",
        "awesome",
        "cool",
        "great",
        "powerful",
        "anything",
        "whatever",
    )
    generic_markers = (
        "\u7cfb\u7edf",
        "\u9879\u76ee",
        "\u5e94\u7528",
        "\u7f51\u7ad9",
        "system",
        "project",
        "app",
        "website",
    )
    return any(marker in normalized for marker in generic_markers) and (
        any(marker in normalized for marker in vague_markers) or len(normalized) <= 18
    )


def looks_like_secret_blocked_request(user_text: str | None) -> bool:
    normalized = normalize_text_for_match(user_text or "")
    if not normalized:
        return False
    sensitive_markers = (
        "\u5fae\u4fe1\u652f\u4ed8",
        "\u652f\u4ed8\u5b9d",
        "\u652f\u4ed8",
        "\u77ed\u4fe1",
        "\u90ae\u4ef6\u53d1\u9001",
        "\u5fae\u4fe1\u767b\u5f55",
        "\u7b2c\u4e09\u65b9\u767b\u5f55",
        "\u90e8\u7f72\u5230",
        "\u4e0a\u7ebf",
        "\u751f\u4ea7\u73af\u5883",
        "wechat pay",
        "alipay",
        "stripe",
        "payment",
        "sms",
        "email provider",
        "oauth",
        "api key",
        "apikey",
        "secret",
        "deploy",
        "production",
    )
    placeholder_markers = (
        "\u5360\u4f4d",
        "\u6a21\u677f",
        "\u793a\u4f8b",
        "\u5047\u6570\u636e",
        "placeholder",
        "mock",
        "example",
        "template",
    )
    return any(marker in normalized for marker in sensitive_markers) and not any(
        marker in normalized for marker in placeholder_markers
    )


def clarification_message_for_request(user_text: str | None) -> str | None:
    if looks_like_secret_blocked_request(user_text):
        return (
            "\u8fd9\u4e2a\u9700\u8981\u5148\u786e\u8ba4\u5173\u952e\u4fe1\u606f\uff0c\u6211\u4e0d\u4f1a\u4f2a\u9020\u5bc6\u94a5\u6216\u751f\u4ea7\u914d\u7f6e\u3002\n\n"
            "\u8bf7\u544a\u8bc9\u6211\uff1a\u8981\u63a5\u5165\u7684\u5e73\u53f0\u6216\u670d\u52a1\u3001\u662f\u5426\u53ea\u9700\u8981\u5360\u4f4d\u914d\u7f6e/\u6a21\u62df\u6d41\u7a0b\u3001\u56de\u8c03\u5730\u5740\u6216\u8fd0\u884c\u73af\u5883\u8981\u6c42\u3002"
        )
    if looks_like_too_vague_agentic_request(user_text):
        return (
            "\u8fd9\u4e2a\u9700\u6c42\u8fd8\u592a\u6cdb\uff0c\u6211\u9700\u8981\u5148\u786e\u8ba4\u4e00\u4e2a\u5173\u952e\u70b9\uff1a"
            "\u4f60\u60f3\u505a\u4ec0\u4e48\u7c7b\u578b\u7684\u7cfb\u7edf\uff1f\n\n"
            "\u4f8b\u5982\uff1a\u5b66\u751f\u6210\u7ee9\u7ba1\u7406\u3001\u5546\u54c1\u5e93\u5b58\u3001\u535a\u5ba2\u3001\u5ba2\u6237 CRM\u3001\u4efb\u52a1\u7ba1\u7406\u3002"
            "\u4f60\u7ed9\u51fa\u4e1a\u52a1\u65b9\u5411\u540e\uff0c\u6211\u4f1a\u81ea\u52a8\u9009\u62e9\u9ed8\u8ba4\u6280\u672f\u6808\u5e76\u9010\u6b65\u521b\u5efa\u3001\u9a8c\u8bc1\u3002"
        )
    return None


def task_maturity_label(user_text: str | None) -> str:
    if looks_like_secret_blocked_request(user_text):
        return "needs_external_details"
    if looks_like_too_vague_agentic_request(user_text):
        return "needs_clarification"
    if looks_like_agentic_execution_request(user_text):
        return "ready_for_agentic_execution"
    return "normal"


def agentic_workspace_bootstrap_command(user_text: str, *, stepwise: bool = False) -> str:
    target_path = workspace_target_from_user_path(extract_windows_path_candidate(user_text))
    path_expr = shell_path_literal(target_path) if target_path else "'.'"
    if stepwise:
        stage_message = (
            "Write-Output 'STEPWISE_AGENTIC_STAGE=inspect'; "
            "Write-Output 'Large agentic request detected. This is the local inspection stage; do not treat it as final completion.'; "
            "Write-Output 'Use this result to choose the next small phase, then continue with one practical tool batch at a time.'; "
        )
    else:
        stage_message = (
            "Write-Output 'User request requires autonomous implementation. Inspect this workspace first, then continue with tool calls to create or modify files until the task is complete.'; "
        )
    return (
        "$ErrorActionPreference = 'Continue'; "
        f"$target = {path_expr}; "
        "if (-not (Test-Path -LiteralPath $target)) { New-Item -ItemType Directory -Force -Path $target | Out-Null }; "
        "$resolved = Resolve-Path -LiteralPath $target -ErrorAction SilentlyContinue; "
        "Write-Output ('Workspace: ' + $resolved); "
        "Write-Output ''; "
        f"{stage_message}"
        "Write-Output ''; "
        "Write-Output 'Top-level entries:'; "
        "Get-ChildItem -LiteralPath $target -Force -ErrorAction SilentlyContinue | "
        "Select-Object Name, LastWriteTime, Length, Attributes | Format-Table -AutoSize; "
        "Write-Output ''; "
        "Write-Output 'Existing files:'; "
        "if (Get-Command rg -ErrorAction SilentlyContinue) { "
        "rg --files $target | Where-Object { $_ -notmatch '(^|[\\\\/])(\\.git|\\.venv|__pycache__|node_modules|target|dist|build)([\\\\/]|$)' } | Select-Object -First 200 "
        "} else { "
        "Get-ChildItem -LiteralPath $target -Recurse -File -ErrorAction SilentlyContinue | "
        "Where-Object { $_.FullName -notmatch '[\\\\/](\\.git|\\.venv|__pycache__|node_modules|target|dist|build)[\\\\/]' } | "
        "Select-Object -First 200 -ExpandProperty FullName "
        "}; "
        "exit 0"
    )


def deterministic_agentic_bootstrap_request(
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> str | None:
    if body is None or not user_text:
        return None
    if not agentic_task_fallback_enabled():
        return None
    if not preferred_shell_tool_name(tools):
        return None
    if input_items_of_type(body, "function_call", "custom_tool_call", "function_call_output", "custom_tool_call_output"):
        return None
    if clarification_message_for_request(user_text):
        return None
    if not looks_like_agentic_execution_request(user_text):
        return None
    return agentic_workspace_bootstrap_command(user_text)


def deterministic_stepwise_agentic_bootstrap_request(
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> str | None:
    if body is None or not user_text:
        return None
    if not agentic_task_fallback_enabled():
        return None
    if not preferred_shell_tool_name(tools):
        return None
    if not should_use_stepwise_agentic_mode(body, user_text):
        return None
    command = deterministic_file_repair_inspection_request(tools, body, user_text)
    if command:
        return command
    command = deterministic_workspace_inspection_request(tools, body, user_text)
    if command:
        return command
    return agentic_workspace_bootstrap_command(user_text, stepwise=True)


def deterministic_local_shell_fallback(text: str, tools: Any, user_text: str | None) -> list[ParsedToolCall]:
    shell_tool = preferred_shell_tool_name(tools)
    if not fallback_tool_call_enabled() or not shell_tool or not user_text:
        return []
    normalized_reply = normalize_text_for_match(text)
    if not any(pattern in normalized_reply for pattern in NO_TOOL_ACCESS_PATTERNS):
        return []
    command = local_workspace_inspection_command(user_text)
    if not command:
        return []
    return [
        ParsedToolCall(
            name=shell_tool,
            namespace=None,
            arguments=shell_tool_arguments(shell_tool, command),
            kind="function",
            call_id=openai_id("call"),
            item_id=openai_id("fc"),
        )
    ]


def looks_like_planned_file_read(text: str) -> bool:
    normalized = normalize_text_for_match(text)
    plan_markers = (
        "我先读",
        "我会读",
        "我先查看",
        "我会查看",
        "我先打开",
        "我会打开",
        "我先用 shell",
        "我会用 shell",
        "先读几个核心",
        "打开几个核心",
        "查看几个核心",
        "read a few",
        "read the key",
        "open the key",
        "inspect the key",
        "use shell to read",
        "use shell to open",
    )
    file_markers = (
        ".py",
        "readme",
        "package.json",
        "pyproject",
        "requirements",
        "核心文件",
        "源码文件",
        "入口",
        "文件内容",
        "files",
    )
    return any(marker in normalized for marker in plan_markers) and any(marker in normalized for marker in file_markers)


def planned_file_read_fallback(
    text: str,
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> list[ParsedToolCall]:
    shell_tool = preferred_shell_tool_name(tools)
    if not fallback_tool_call_enabled() or not project_analysis_fallback_enabled() or not shell_tool:
        return []
    if not looks_like_planned_file_read(text):
        return []
    if body is not None and tool_outputs_contain_text(body, "--- sana_chat_interactive.py", "--- sana2api\\server.py"):
        return []
    command = local_workspace_inspection_command(user_text or text)
    if not command:
        command = project_analysis_command_for_path("'.'")
    return [
        ParsedToolCall(
            name=shell_tool,
            namespace=None,
            arguments=shell_tool_arguments(shell_tool, command),
            kind="function",
            call_id=openai_id("call"),
            item_id=openai_id("fc"),
        )
    ]


def looks_like_write_request(user_text: str | None) -> bool:
    normalized = normalize_text_for_match(user_text or "")
    if not normalized:
        return False
    return any(
        marker in normalized
        for marker in (
            "修改",
            "改",
            "写入",
            "替换",
            "更新",
            "帮我修改",
            "帮我改",
            "edit",
            "modify",
            "write",
            "replace",
            "update",
        )
    )


def extract_main_py_code_from_reply(text: str) -> str | None:
    if "main.py" not in normalize_text_for_match(text):
        return None
    for block in extract_fenced_blocks(text):
        candidate = block.strip()
        if not candidate or candidate.startswith(("{", "[")):
            continue
        if any(marker in candidate for marker in ("def main", "print(", "__name__")):
            return candidate.rstrip() + "\n"
    return None


def set_content_command(path: str, content: str) -> str:
    encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
    literal_path = powershell_single_quote(path)
    return (
        f"$content = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}')); "
        f"Set-Content -LiteralPath {literal_path} -Value $content -Encoding UTF8"
    )


def extract_choice_output(user_text: str, choice: str) -> str | None:
    selector = r"(?:\u8f93\u5165|\u9009\u62e9|\u9009|input|choose|choice)"
    output_verb = r"(?:\u8f93\u51fa|\u6253\u5370|\u663e\u793a|print)"
    separator = r"(?:\s*(?:\u65f6|\u7684\u65f6\u5019|\u5c31|\u5219|:|\uff1a|->|=>)?\s*)"
    quote_chars = "\"'`\u201c\u201d\u2018\u2019"
    stop = rf"(?=\s*(?:[,.;\u3001\uff0c\u3002\uff1b]|{selector}\s*[12]|[12]{separator}{output_verb}|$))"
    patterns = (
        rf"{selector}\s*{re.escape(choice)}{separator}{output_verb}\s*(?P<target>.+?){stop}",
        rf"{re.escape(choice)}{separator}{output_verb}\s*(?P<target>.+?){stop}",
    )
    for pattern in patterns:
        match = re.search(pattern, user_text, re.IGNORECASE | re.DOTALL)
        if match:
            target = match.group("target").strip().strip(quote_chars).strip()
            if target:
                return target
    return None


def two_choice_main_py_code(user_text: str) -> str | None:
    normalized = normalize_text_for_match(user_text)
    if "main.py" not in normalized:
        return None
    if not any(marker in normalized for marker in ("\u8f93\u5165", "\u9009", "input", "choose", "choice")):
        return None
    if not any(marker in normalized for marker in ("\u8f93\u51fa", "\u6253\u5370", "\u663e\u793a", "print")):
        return None
    output_one = extract_choice_output(user_text, "1")
    output_two = extract_choice_output(user_text, "2")
    if not output_one or not output_two:
        return None
    prompt = "\u8bf7\u8f93\u5165\u9009\u9879: "
    invalid = "\u65e0\u6548\u8f93\u5165"
    return "\n".join(
        [
            "def main() -> None:",
            f"    choice = input({json.dumps(prompt, ensure_ascii=False)})",
            '    if choice == "1":',
            f"        print({json.dumps(output_one, ensure_ascii=False)})",
            '    elif choice == "2":',
            f"        print({json.dumps(output_two, ensure_ascii=False)})",
            "    else:",
            f"        print({json.dumps(invalid, ensure_ascii=False)})",
            "",
            "",
            'if __name__ == "__main__":',
            "    main()",
            "",
        ]
    )


def replace_main_py_with_code_patch(code: str) -> str:
    lines = code.splitlines()
    return (
        "*** Begin Patch\n"
        "*** Delete File: main.py\n"
        "*** Add File: main.py\n"
        + "".join(f"+{line}\n" for line in lines)
        + "*** End Patch\n"
    )


def main_py_write_fallback(
    text: str,
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> list[ParsedToolCall]:
    shell_tool = preferred_shell_tool_name(tools)
    if not fallback_tool_call_enabled() or not shell_tool or not body or not looks_like_write_request(user_text):
        return []
    if input_items_of_type(body, "function_call", "custom_tool_call", "function_call_output", "custom_tool_call_output"):
        return []
    code = extract_main_py_code_from_reply(text)
    if not code:
        return []
    return [
        ParsedToolCall(
            name=shell_tool,
            namespace=None,
            arguments=shell_tool_arguments(shell_tool, set_content_command(".\\main.py", code)),
            kind="function",
            call_id=openai_id("call"),
            item_id=openai_id("fc"),
        )
    ]


def extract_simple_print_target(user_text: str) -> str | None:
    patterns = (
        r"main\.py.*?输出[\"“”']?(?P<target>[^\s\"“”'`，。!?]+)",
        r"main\.py.*?(?:改为|修改为|替换为)[^\n\r]*?输出[\"“”']?(?P<target>[^\s\"“”'`，。!?]+)",
        r"main\.py.*?(?:to\s+print|print)[\s:：]*[\"“”'](?P<target>[^\"“”']+)[\"“”']",
        r"main\.py.*?print\s*\(?[\"“”'](?P<target>[^\"“”']+)[\"“”']\)?",
    )
    for pattern in patterns:
        match = re.search(pattern, user_text, re.IGNORECASE | re.DOTALL)
        if match:
            target = match.group("target").strip()
            if target:
                return target
    return None


def replace_main_py_patch(target: str) -> str:
    return (
        "*** Begin Patch\n"
        "*** Delete File: main.py\n"
        "*** Add File: main.py\n"
        f'+print("{target}")\n'
        "*** End Patch\n"
    )


def complex_main_py_request(user_text: str) -> bool:
    normalized = normalize_text_for_match(user_text)
    if "main.py" not in normalized:
        return False
    complex_markers = (
        "\u8f93\u5165",
        "\u5224\u65ad",
        "\u5206\u652f",
        "\u6761\u4ef6",
        "\u9009\u62e9",
        "\u9009",
        "input",
        "if",
        "elif",
        "else",
        "branch",
        "condition",
        "choice",
    )
    if any(marker in normalized for marker in complex_markers):
        return True
    output_markers = ("\u8f93\u51fa", "print")
    return "1" in normalized and "2" in normalized and any(marker in normalized for marker in output_markers)


def simple_main_py_print_line(user_text: str) -> str | None:
    normalized = normalize_text_for_match(user_text)
    if "main.py" not in normalized:
        return None
    if complex_main_py_request(user_text):
        return None
    if not any(marker in normalized for marker in ("改", "修改", "edit", "change", "replace", "输出", "print")):
        return None
    target = extract_simple_print_target(user_text)
    if not target:
        return None
    return f"print({json.dumps(target, ensure_ascii=False)})"


def simple_main_py_apply_patch(user_text: str) -> str | None:
    code = two_choice_main_py_code(user_text)
    if code:
        return replace_main_py_with_code_patch(code)
    print_line = simple_main_py_print_line(user_text)
    if not print_line:
        return None
    return (
        "*** Begin Patch\n"
        "*** Delete File: main.py\n"
        "*** Add File: main.py\n"
        f"+{print_line}\n"
        "*** End Patch\n"
    )


def powershell_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def simple_main_py_shell_command(user_text: str) -> str | None:
    code = two_choice_main_py_code(user_text)
    if code:
        return set_content_command(".\\main.py", code)
    print_line = simple_main_py_print_line(user_text)
    if not print_line:
        return None
    quoted_content = powershell_single_quote(print_line)
    return f"Set-Content -LiteralPath '.\\main.py' -Value {quoted_content} -Encoding UTF8"


def extract_python_filename(text: str) -> str:
    match = re.search(r"(?P<name>[A-Za-z0-9_.-]+\.py)\b", text or "", re.IGNORECASE)
    if match:
        name = match.group("name")
        if "\\" not in name and "/" not in name:
            return name
    return "hello.py"


def extract_python_print_target(user_text: str, reply_text: str = "") -> str | None:
    haystacks = [strip_sana_artifacts(user_text or ""), strip_sana_artifacts(reply_text or "")]
    patterns = (
        r"print\s*\(\s*[\"'](?P<target>[^\"']+)[\"']\s*\)",
        r"(?:\u8f93\u51fa|\u6253\u5370|print)\s*[\"'\u201c\u201d\u2018\u2019]?(?P<target>[^,.;\s\"'\u3001\uff0c\u3002\uff1b\u201c\u201d\u2018\u2019`<>]+)",
    )
    for haystack in haystacks:
        for pattern in patterns:
            match = re.search(pattern, haystack, re.IGNORECASE | re.DOTALL)
            if match:
                target = match.group("target").strip()
                if target:
                    return target
    return None


def looks_like_python_print_file_request(user_text: str | None) -> bool:
    normalized = normalize_text_for_match(user_text or "")
    if not normalized:
        return False
    file_markers = ("python", ".py", "py\u6587\u4ef6", "python\u6587\u4ef6")
    action_markers = ("\u65b0\u5efa", "\u521b\u5efa", "\u751f\u6210", "\u5199", "create", "new", "write", "generate")
    output_markers = ("\u8f93\u51fa", "\u6253\u5370", "print")
    return (
        any(marker in normalized for marker in file_markers)
        and any(marker in normalized for marker in action_markers)
        and any(marker in normalized for marker in output_markers)
    )


def python_print_file_shell_command(user_text: str, reply_text: str = "") -> str | None:
    if not looks_like_python_print_file_request(user_text):
        return None
    target = extract_python_print_target(user_text, reply_text)
    if not target:
        return None
    filename = extract_python_filename(user_text) if ".py" in user_text.lower() else extract_python_filename(reply_text)
    code = f"print({json.dumps(target, ensure_ascii=False)})\n"
    path = f".\\{filename}"
    return (
        f"{set_content_command(path, code)}; "
        "$env:PYTHONIOENCODING='utf-8'; "
        f"python -m py_compile {powershell_single_quote(path)}; "
        f"python {powershell_single_quote(path)}"
    )


def deterministic_python_print_file_shell_request(
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> str | None:
    if body is None or not user_text or has_tool(tools, "apply_patch"):
        return None
    if input_items_of_type(body, "function_call_output", "custom_tool_call_output"):
        return None
    if not preferred_shell_tool_name(tools):
        return None
    return python_print_file_shell_command(user_text)


def python_print_file_write_fallback(
    text: str,
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> list[ParsedToolCall]:
    shell_tool = preferred_shell_tool_name(tools)
    if not fallback_tool_call_enabled() or not shell_tool or not body or not user_text:
        return []
    normalized_reply = normalize_text_for_match(text)
    if not any(marker in normalized_reply for marker in ("\u5931\u8d25", "\u4f60\u53ef\u4ee5", "\u5185\u5bb9\u5982\u4e0b", "failed", "you can")):
        return []
    command = python_print_file_shell_command(user_text, text)
    if not command:
        return []
    return [
        ParsedToolCall(
            name=shell_tool,
            namespace=None,
            arguments=shell_tool_arguments(shell_tool, command),
            kind="function",
            call_id=openai_id("call"),
            item_id=openai_id("fc"),
        )
    ]


def looks_like_fake_completion_risk(user_text: str | None, reply_text: str | None) -> bool:
    if not looks_like_agentic_execution_request(user_text):
        return False
    normalized_reply = normalize_text_for_match(reply_text or "")
    if not normalized_reply:
        return False
    completion_markers = (
        "\u5df2\u7ecf",
        "\u5df2\u521b\u5efa",
        "\u521b\u5efa\u597d",
        "\u5199\u5165\u6210\u529f",
        "\u5df2\u751f\u6210",
        "created",
        "written",
        "generated",
        "done",
    )
    return any(marker in normalized_reply for marker in completion_markers) and bool(
        extract_windows_path_candidate(reply_text or "")
    )


def claimed_path_verification_command(reply_text: str) -> str | None:
    path = sanitize_creation_path_candidate(extract_windows_path_candidate(reply_text))
    if not path:
        return None
    literal = powershell_single_quote(path)
    return (
        "$ErrorActionPreference='Continue'; "
        f"$target={literal}; "
        "Write-Output ('CLAIMED_PATH: ' + $target); "
        "if (Test-Path -LiteralPath $target) { "
        "Write-Output 'CLAIMED_PATH_EXISTS'; "
        "if (Test-Path -LiteralPath $target -PathType Leaf) { "
        "Get-Item -LiteralPath $target | Select-Object FullName,Length,LastWriteTime | Format-List; "
        "Write-Output '--- FILE_HEAD ---'; Get-Content -LiteralPath $target -Encoding UTF8 | Select-Object -First 80 "
        "} else { "
        "Get-ChildItem -LiteralPath $target -Force | Select-Object Name,Length,LastWriteTime,Attributes | Format-Table -AutoSize "
        "} "
        "} else { "
        "Write-Output 'CLAIMED_PATH_MISSING'; "
        "Write-Output 'The assistant claimed this path was created, but it does not exist. Emit a follow-up tool call to actually create the requested project/files, then verify again.'; "
        "exit 1 "
        "}"
    )


def fake_completion_verification_fallback(
    text: str,
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> list[ParsedToolCall]:
    shell_tool = preferred_shell_tool_name(tools)
    if not fallback_tool_call_enabled() or not shell_tool or not body or not user_text:
        return []
    if not looks_like_fake_completion_risk(user_text, text):
        return []
    command = claimed_path_verification_command(text)
    if not command:
        return []
    return [
        ParsedToolCall(
            name=shell_tool,
            namespace=None,
            arguments=shell_tool_arguments(shell_tool, command),
            kind="function",
            call_id=openai_id("call"),
            item_id=openai_id("fc"),
        )
    ]


def infer_project_root_from_markdown(text: str) -> str | None:
    for block in extract_fenced_blocks(text):
        lines = [line.strip() for line in block.replace("\\", "/").splitlines() if line.strip()]
        if not lines:
            continue
        first = lines[0].strip("`").strip()
        match = re.match(r"^(?P<root>[A-Za-z0-9_. -]+)/$", first)
        if match and any(re.search(r"\.[A-Za-z0-9]{1,12}\b", line) for line in lines[1:]):
            root = match.group("root").strip()
            if root and root not in {".", ".."}:
                return root
    return None


def normalize_generated_relative_path(path: str, project_root: str | None = None) -> str | None:
    candidate = path.strip().strip("`").strip().replace("/", "\\")
    candidate = re.sub(r"\\+", r"\\", candidate)
    if not candidate or "\x00" in candidate:
        return None
    if re.match(r"^[A-Za-z]:\\", candidate):
        return clean_windows_path_candidate(candidate)
    parts = [part.strip() for part in candidate.split("\\") if part.strip()]
    if not parts or any(part in {".", ".."} for part in parts):
        return None
    command_like_prefixes = ("node ", "python ", "py ", "npm ", "npx ", "pnpm ", "yarn ", "bun ", "cd ")
    if any(part.lower().startswith(command_like_prefixes) for part in parts):
        return None
    candidate = "\\".join(parts)
    if project_root:
        normalized_root = project_root.strip().strip("\\/").replace("/", "\\")
        if normalized_root and not candidate.lower().startswith(normalized_root.lower() + "\\"):
            candidate = f"{normalized_root}\\{candidate}"
    return candidate


def looks_like_markdown_explanation(content: str) -> bool:
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if not lines:
        return False
    markdownish = sum(
        1
        for line in lines
        if line.startswith(("-", "*", "  -", ">"))
        or re.match(r"^\d+\.", line)
        or line.startswith("#")
    )
    prose_markers = ("说明", "当前内容", "你可以", "如果", "回复", "路径", "运行", "验证")
    return markdownish >= max(1, len(lines) // 2) and any(marker in content for marker in prose_markers)


def looks_like_generated_file_content(path: str, content: str, fenced: bool) -> bool:
    candidate = content.strip()
    if not candidate:
        return False
    if fenced:
        return True
    if looks_like_markdown_explanation(candidate):
        return False

    suffix = Path(path.replace("\\", "/")).suffix.lower()
    if suffix in {".html", ".htm"}:
        return bool(re.search(r"<!doctype\s+html|<html\b|<body\b|<div\b|<script\b", candidate, re.IGNORECASE))
    if suffix in {".css", ".scss"}:
        return "{" in candidate and "}" in candidate and ":" in candidate
    if suffix in {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}:
        return bool(
            re.search(
                r"\b(const|let|var|function|class|import|export|require|module\.exports|document|fetch)\b|=>",
                candidate,
            )
        )
    if suffix == ".json":
        return candidate.startswith(("{", "["))
    if suffix in {".py", ".ps1", ".bat", ".cmd", ".md", ".txt", ".yml", ".yaml"}:
        return True
    return True


def extract_generated_file_blocks(text: str) -> list[tuple[str, str]]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    path_pattern = re.compile(r"(?:路径|path)\s*[：:]\s*`?(?P<path>[A-Za-z]:\\[^`\s]+)`?", re.IGNORECASE)
    section_pattern = re.compile(r"^\s*(?:[-—]{3,}|\d+\.\s+\S+)")
    heading_path_pattern = re.compile(
        r"^\s*(?:#{1,6}\s*)?(?:[-*]\s*)?(?:\d+\.\s*)?(?:[^\r\n`：:]{0,40}[：:]\s*)?`?(?P<path>(?:[A-Za-z0-9_. -]+[\\/])+[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,12})`?\s*$",
        re.IGNORECASE,
    )
    blocks: list[tuple[str, str]] = []
    index = 0
    project_root = infer_project_root_from_markdown(text)

    while index < len(lines):
        match = path_pattern.search(lines[index])
        path: str | None = None
        if match:
            path = clean_windows_path_candidate(match.group("path"))
        else:
            heading_match = heading_path_pattern.search(lines[index])
            if heading_match:
                path = normalize_generated_relative_path(heading_match.group("path"), project_root)
        if not path:
            index += 1
            continue

        if not path or not re.search(r"\.[A-Za-z0-9]{1,8}$", path):
            index += 1
            continue

        index += 1
        while index < len(lines) and not lines[index].strip():
            index += 1

        content_lines: list[str] = []
        fenced = False
        if index < len(lines) and lines[index].strip().startswith("```"):
            fenced = True
            index += 1
            while index < len(lines) and not lines[index].strip().startswith("```"):
                content_lines.append(lines[index])
                index += 1
            if index < len(lines):
                index += 1
        else:
            while index < len(lines):
                if (
                    path_pattern.search(lines[index])
                    or heading_path_pattern.search(lines[index])
                    or section_pattern.match(lines[index])
                ):
                    break
                content_lines.append(lines[index])
                index += 1

        content = "\n".join(content_lines).strip("\n")
        if looks_like_generated_file_content(path, content, fenced):
            blocks.append((path, content))

    return blocks


def generated_file_write_command(blocks: list[tuple[str, str]]) -> str:
    commands = ["$ErrorActionPreference='Stop'"]
    for path, content in blocks:
        encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
        literal = powershell_single_quote(path)
        commands.extend(
            [
                f"$path={literal}",
                "$parent=Split-Path -Parent $path",
                "if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }",
                f"$content=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}'))",
                "$encoding=[Text.UTF8Encoding]::new($false)",
                "[IO.File]::WriteAllText($path,$content,$encoding)",
                "Write-Output ('WROTE_FILE: ' + $path)",
            ]
        )
    commands.append("Write-Output 'WRITE_COMPLETE'")
    commands.append("Get-Item -LiteralPath @(" + ",".join(powershell_single_quote(path) for path, _ in blocks) + ") | Select-Object FullName,Length,LastWriteTime | Format-Table -AutoSize")
    return "; ".join(commands)


def missing_claimed_path_write_fallback(
    text: str,
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> list[ParsedToolCall]:
    shell_tool = preferred_shell_tool_name(tools)
    if not fallback_tool_call_enabled() or not shell_tool or not body or not user_text:
        return []
    if not looks_like_agentic_execution_request(user_text):
        return []
    if not tool_outputs_contain_text(body, "CLAIMED_PATH_MISSING"):
        return []
    blocks = extract_generated_file_blocks(text)
    if not blocks:
        return []
    command = generated_file_write_command(blocks)
    return [
        ParsedToolCall(
            name=shell_tool,
            namespace=None,
            arguments=shell_tool_arguments(shell_tool, command),
            kind="function",
            call_id=openai_id("call"),
            item_id=openai_id("fc"),
        )
    ]


def generated_file_blocks_write_fallback(
    text: str,
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> list[ParsedToolCall]:
    shell_tool = preferred_shell_tool_name(tools)
    if not fallback_tool_call_enabled() or not shell_tool or not body or not user_text:
        return []
    if not looks_like_agentic_execution_request(user_text):
        return []
    blocks = extract_generated_file_blocks(text)
    if not blocks:
        return []
    command = generated_file_write_command(blocks)
    return [
        ParsedToolCall(
            name=shell_tool,
            namespace=None,
            arguments=shell_tool_arguments(shell_tool, command),
            kind="function",
            call_id=openai_id("call"),
            item_id=openai_id("fc"),
        )
    ]


def manual_file_creation_protocol_fallback(
    text: str,
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> list[ParsedToolCall]:
    shell_tool = preferred_shell_tool_name(tools)
    if not fallback_tool_call_enabled() or not shell_tool or not body or not user_text:
        return []
    if not looks_like_agentic_execution_request(user_text):
        return []
    if not looks_like_manual_file_creation_reply(text):
        return []
    if extract_generated_file_blocks(text):
        return []
    command = (
        "Write-Output 'MANUAL_FILE_CREATION_REPLY_WITHOUT_TOOL_CALL'; "
        "Write-Output 'The assistant described manual copy/save steps but did not emit executable tool calls or parseable file blocks.'; "
        "Write-Output 'Retry through Sana: analyze the original request, then emit actual tool-call tags to create/edit files and verify them. Do not give manual copy instructions as the final answer.'"
    )
    return [
        ParsedToolCall(
            name=shell_tool,
            namespace=None,
            arguments=shell_tool_arguments(shell_tool, command),
            kind="function",
            call_id=openai_id("call"),
            item_id=openai_id("fc"),
        )
    ]


def unverified_agentic_completion_fallback(
    text: str,
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> list[ParsedToolCall]:
    shell_tool = preferred_shell_tool_name(tools)
    if not fallback_tool_call_enabled() or not shell_tool or not body or not user_text:
        return []
    if not looks_like_agentic_execution_request(user_text):
        return []
    if tool_outputs_contain_text(body, "UNVERIFIED_AGENTIC_COMPLETION_WITHOUT_TOOL_CALL"):
        return []
    if tool_outputs_contain_text(body, "WROTE_FILE", "WRITE_COMPLETE"):
        return []
    if parse_sana_tool_calls(text, tools) or parse_json_sana_tool_calls(text, tools):
        return []
    if extract_generated_file_blocks(text):
        return []
    normalized = normalize_text_for_match(text)
    unverified_markers = (
        "\u542f\u52a8\u8bf4\u660e",
        "\u9879\u76ee\u7ed3\u6784",
        "\u6587\u4ef6\u5df2\u5c31\u4f4d",
        "\u6240\u6709\u6587\u4ef6",
        "\u5df2\u5c31\u4f4d",
        "\u5df2\u7ecf\u5199\u597d",
        "\u5df2\u521b\u5efa",
        "\u5df2\u5b8c\u6210",
        "startup",
        "project structure",
        "files are ready",
        "created",
        "completed",
        "implemented",
    )
    if not any(marker in normalized for marker in unverified_markers):
        return []
    command = (
        "Write-Output 'UNVERIFIED_AGENTIC_COMPLETION_WITHOUT_TOOL_CALL'; "
        "Write-Output 'The assistant claimed implementation progress or completion, but this turn has no executed file-writing tool results.'; "
        "Write-Output 'Retry through Sana: emit actual tool-call tags to create/edit files and verify them. Do not provide startup instructions until tools have written and verified files.'"
    )
    return [
        ParsedToolCall(
            name=shell_tool,
            namespace=None,
            arguments=shell_tool_arguments(shell_tool, command),
            kind="function",
            call_id=openai_id("call"),
            item_id=openai_id("fc"),
        )
    ]


def repeated_unverified_agentic_completion_message(
    text: str,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> str | None:
    if not body or not user_text:
        return None
    if not looks_like_agentic_execution_request(user_text):
        return None
    if not tool_outputs_contain_text(body, "UNVERIFIED_AGENTIC_COMPLETION_WITHOUT_TOOL_CALL"):
        return None
    if tool_outputs_contain_text(body, "WROTE_FILE", "WRITE_COMPLETE", "VERIFY_OK", "PROJECT_CREATED"):
        return None
    if not agentic_completion_claim(text):
        return None
    return (
        "Sana still claimed completion after the client reported that no executable "
        "file-writing tool call had run. The proxy blocked that unverified completion "
        "instead of returning it as a successful result. Retry the task so Sana emits "
        "real client tool calls, or inspect the previous tool output for details."
    )



def looks_like_manual_file_creation_reply(text: str | None) -> bool:
    normalized = normalize_text_for_match(text or "")
    if not normalized:
        return False
    markers = (
        "\u4f60\u53ea\u9700\u8981",
        "\u624b\u52a8",
        "\u65b0\u5efa\u4e00\u4e2a\u6587\u4ef6",
        "\u590d\u5236\u8fdb\u53bb",
        "\u4fdd\u5b58",
        "\u53cc\u51fb",
        "copy",
        "save",
        "create a file",
        "manually",
    )
    return any(marker in normalized for marker in markers)


def extract_mentioned_filename(text: str, extensions: tuple[str, ...] = (".py",)) -> str | None:
    extension_pattern = "|".join(re.escape(ext.lstrip(".")) for ext in extensions)
    match = re.search(
        rf"(?P<name>[A-Za-z0-9_.-]+\.({extension_pattern}))(?=$|[^A-Za-z0-9_.-])",
        text or "",
        re.IGNORECASE,
    )
    if not match:
        return None
    name = match.group("name")
    if "\\" in name or "/" in name:
        return None
    return name


def looks_like_file_repair_request(user_text: str | None) -> bool:
    normalized = normalize_text_for_match(user_text or "")
    if not normalized or not extract_mentioned_filename(user_text or ""):
        return False
    repair_markers = (
        "\u4fee\u590d",
        "\u68c0\u67e5",
        "\u574f\u4e86",
        "\u6539\u574f",
        "\u62a5\u9519",
        "\u51fa\u9519",
        "\u8fd0\u884c\u4e0d\u4e86",
        "\u4e0d\u80fd\u8fd0\u884c",
        "\u600e\u4e48\u6ca1\u6709\u68c0\u67e5",
        "repair",
        "fix",
        "broken",
        "check",
        "error",
        "fails",
        "not run",
    )
    return any(marker in normalized for marker in repair_markers)


def file_repair_inspection_command(user_text: str) -> str | None:
    filename = extract_mentioned_filename(user_text)
    if not filename:
        return None
    quoted_name = powershell_single_quote(filename)
    explicit_path = extract_windows_path(user_text)
    explicit_expr = powershell_single_quote(explicit_path) if explicit_path else "$null"
    return (
        "$ErrorActionPreference='Continue'; "
        f"$name={quoted_name}; "
        f"$explicit={explicit_expr}; "
        "$matches=@(); "
        "if ($explicit -and (Test-Path -LiteralPath $explicit -PathType Leaf)) { $matches += (Resolve-Path -LiteralPath $explicit).Path }; "
        "if (Test-Path -LiteralPath $name -PathType Leaf) { $matches += (Resolve-Path -LiteralPath $name).Path }; "
        "Get-ChildItem -LiteralPath . -Recurse -File -Filter $name -ErrorAction SilentlyContinue | "
        "Where-Object { $_.FullName -notmatch '[\\\\/](\\.git|\\.venv|__pycache__|node_modules|target|dist|build)[\\\\/]' } | "
        "Select-Object -First 10 | ForEach-Object { $matches += $_.FullName }; "
        "$matches = $matches | Select-Object -Unique; "
        "if (-not $matches -or $matches.Count -eq 0) { Write-Output ('FILE_NOT_FOUND: ' + $name); exit 1 }; "
        "foreach ($path in $matches) { "
        "Write-Output ('--- FILE: ' + $path); "
        "Write-Output '--- CONTENT_WITH_LINE_NUMBERS ---'; "
        "$lineNo=1; Get-Content -LiteralPath $path -Encoding UTF8 | ForEach-Object { '{0,4}: {1}' -f $lineNo, $_; $lineNo++ }; "
        "if ($path -like '*.py') { "
        "Write-Output '--- PYTHON_COMPILE_CHECK ---'; "
        "$env:PYTHONIOENCODING='utf-8'; python -m py_compile $path 2>&1; "
        "Write-Output ('PY_COMPILE_EXIT_CODE=' + $LASTEXITCODE); "
        "} "
        "} "
        "Write-Output 'If any check fails, emit a follow-up tool call that edits the broken file and then verifies it again.'"
    )


def deterministic_file_repair_inspection_request(
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> str | None:
    if body is None or not user_text:
        return None
    if input_items_of_type(body, "function_call", "custom_tool_call", "function_call_output", "custom_tool_call_output"):
        return None
    if not preferred_shell_tool_name(tools):
        return None
    if not looks_like_file_repair_request(user_text):
        return None
    return file_repair_inspection_command(user_text)


def deterministic_workspace_inspection_request(
    tools: Any,
    body: dict[str, Any] | None,
    user_text: str | None,
) -> str | None:
    if body is None or not user_text:
        return None
    if input_items_of_type(body, "function_call", "custom_tool_call", "function_call_output", "custom_tool_call_output"):
        return None
    if not preferred_shell_tool_name(tools):
        return None
    return local_workspace_inspection_command(user_text)


def latest_user_text_from_request(body: dict[str, Any]) -> str | None:
    input_value = request_input_value(body)
    if isinstance(input_value, list):
        return find_latest_user_text(input_value)
    if isinstance(input_value, str):
        return input_value.strip() or None
    text = content_to_text(input_value).strip()
    return text or None


def input_items_of_type(body: dict[str, Any], *item_types: str) -> list[dict[str, Any]]:
    input_value = request_input_value(body)
    if not isinstance(input_value, list):
        return []
    wanted = set(item_types)
    return [item for item in input_value if isinstance(item, dict) and str(item.get("type")) in wanted]


def tool_outputs_contain_text(body: dict[str, Any], *patterns: str) -> bool:
    for item in input_items_of_type(body, "function_call_output", "custom_tool_call_output"):
        output = format_tool_output_for_analysis(item.get("output"))
        haystack = normalize_text_for_match(output)
        if any(pattern.lower() in haystack for pattern in patterns):
            return True
    return False


def latest_workspace_path_from_tool_outputs(body: dict[str, Any]) -> str | None:
    for item in reversed(input_items_of_type(body, "function_call_output", "custom_tool_call_output")):
        output = format_tool_output_for_analysis(item.get("output"))
        match = re.search(r"Workspace:\s*(?P<path>[A-Za-z]:\\[^\r\n]+)", output)
        if match:
            return clean_windows_path_candidate(match.group("path"))
    return None


def wrote_files_from_tool_outputs(body: dict[str, Any]) -> list[str]:
    files: list[str] = []
    for item in input_items_of_type(body, "function_call_output", "custom_tool_call_output"):
        output = format_tool_output_for_analysis(item.get("output"))
        for line in output.splitlines():
            if "WROTE_FILE:" not in line:
                continue
            raw_path = line.split("WROTE_FILE:", 1)[1].strip().strip("'\"`")
            if not raw_path:
                continue
            if re.match(r"^[A-Za-z]:\\", raw_path):
                path = clean_windows_path_candidate(raw_path)
            else:
                path = normalize_generated_relative_path(raw_path)
            if path:
                files.append(path)
    return files


def agentic_success_summary_from_tool_outputs(body: dict[str, Any], user_text: str | None) -> str | None:
    if not looks_like_agentic_execution_request(user_text):
        return None
    outputs = [format_tool_output_for_analysis(item.get("output")) for item in input_items_of_type(body, "function_call_output", "custom_tool_call_output")]
    if not outputs:
        return None
    combined = "\n".join(outputs)
    normalized = normalize_text_for_match(combined)
    success_markers = (
        "write_complete",
        "wrote_file:",
        "created/verified files",
        "verify_ok",
        "project_created",
        "claimed_path_exists",
    )
    if not any(marker in normalized for marker in success_markers):
        return None

    files: list[str] = []
    seen: set[str] = set()
    for path in wrote_files_from_tool_outputs(body):
        if path not in seen:
            files.append(path)
            seen.add(path)
    for output in outputs:
        for match in re.finditer(r"(?P<path>[A-Za-z]:\\[^\r\n]+?\.[A-Za-z0-9]{1,12})", output):
            path = clean_windows_path_candidate(match.group("path"))
            if path and path not in seen:
                files.append(path)
                seen.add(path)

    if files:
        file_lines = "\n".join(f"- {path}" for path in files[:12])
        return f"工具已成功写入并验证项目文件：\n{file_lines}"
    return "工具已成功执行并返回完成标记，项目文件已写入或验证。"


def deterministic_pre_sana_output_items(
    tools: Any,
    body: dict[str, Any],
    user_text: str | None,
) -> list[dict[str, Any]] | None:
    if sana_first_tool_decision_enabled():
        return None
    if not tools or not body:
        return None

    stepwise_command = deterministic_stepwise_agentic_bootstrap_request(tools, body, user_text)
    if stepwise_command:
        shell_tool = preferred_shell_tool_name(tools) or "shell"
        return [
            tool_call_output_item(
                ParsedToolCall(
                    name=shell_tool,
                    namespace=None,
                    arguments=shell_tool_arguments(shell_tool, stepwise_command),
                    kind="function",
                    call_id=openai_id("call"),
                    item_id=openai_id("fc"),
                )
            )
        ]

    if body.get("stream"):
        command = deterministic_workspace_inspection_request(tools, body, user_text)
        if not command:
            command = deterministic_agentic_bootstrap_request(tools, body, user_text)
        if command:
            shell_tool = preferred_shell_tool_name(tools) or "shell"
            return [
                tool_call_output_item(
                    ParsedToolCall(
                        name=shell_tool,
                        namespace=None,
                        arguments=shell_tool_arguments(shell_tool, command),
                        kind="function",
                        call_id=openai_id("call"),
                        item_id=openai_id("fc"),
                    )
                )
            ]

    wrote_files = wrote_files_from_tool_outputs(body)
    if wrote_files and tool_outputs_contain_text(body, "WRITE_COMPLETE"):
        file_lines = "\n".join(f"- {path}" for path in wrote_files)
        return [
            message_output_item(
                openai_id("msg"),
                f"Files were written and verified:\n{file_lines}",
            )
        ]
    success_summary = agentic_success_summary_from_tool_outputs(body, user_text)
    if success_summary:
        return [message_output_item(openai_id("msg"), success_summary)]
    return None


def output_items_from_sana_text(
    text: str,
    tools: Any,
    body: dict[str, Any] | None = None,
    user_text: str | None = None,
    preparsed_tool_calls: list[ParsedToolCall] | None = None,
    preparsed_source: str = "explicit",
) -> list[dict[str, Any]]:
    text = strip_sana_artifacts(text)
    if user_text is None and body is not None:
        user_text = latest_user_text_from_request(body)
    if user_text is not None:
        user_text = strip_sana_artifacts(user_text)
    clarification = None
    if body is not None and not input_items_of_type(
        body,
        "function_call",
        "custom_tool_call",
        "function_call_output",
        "custom_tool_call_output",
    ):
        clarification = clarification_message_for_request(user_text)
    direct_patch = None
    direct_shell = None
    direct_python_shell = None
    direct_repair_shell = deterministic_file_repair_inspection_request(tools, body, user_text)
    direct_workspace_shell = deterministic_workspace_inspection_request(tools, body, user_text)
    direct_agentic_shell = deterministic_agentic_bootstrap_request(tools, body, user_text)
    diagnostics = {
        "updated_at": int(time.time()),
        "user_text": user_text,
        "direct_patch": bool(direct_patch),
        "direct_shell": bool(direct_shell),
        "direct_python_shell": bool(direct_python_shell),
        "direct_repair_shell": bool(direct_repair_shell),
        "direct_workspace_shell": bool(direct_workspace_shell),
        "direct_agentic_shell": bool(direct_agentic_shell),
        "needs_clarification": bool(clarification),
        "task_maturity": task_maturity_label(user_text),
        "has_apply_patch": has_tool(tools, "apply_patch"),
        "shell_tool": preferred_shell_tool_name(tools),
        "tool_names": available_tool_names(tools),
        "fallback_enabled": fallback_tool_call_enabled(),
        "project_analysis_fallback_enabled": project_analysis_fallback_enabled(),
        "agentic_task_fallback_enabled": agentic_task_fallback_enabled(),
        "codex_skills_enabled": codex_skills_enabled(),
        "codex_skills_dir": str(codex_skills_dir()),
        "matched_codex_skills": [skill.name for skill in select_codex_skills(user_text)],
    }
    update_tool_diagnostics(diagnostics)
    if body is not None:
        debug_log("tool conversion diagnostics", diagnostics)
    if clarification:
        return [message_output_item(openai_id("msg"), clarification)]
    tool_calls = preparsed_tool_calls or []
    source = preparsed_source if tool_calls else "explicit"
    if not tool_calls:
        tool_calls = parse_sana_tool_calls(text, tools)
    if not tool_calls:
        tool_calls = parse_json_sana_tool_calls(text, tools)
    if sana_first_tool_decision_enabled():
        if tool_calls:
            debug_log(
                "converted explicit sana tool call",
                {
                    "source": source,
                    "calls": [
                        {
                            "name": call.name,
                            "namespace": call.namespace,
                            "kind": call.kind,
                            "arguments": call.arguments,
                            "call_id": call.call_id,
                        }
                        for call in tool_calls
                    ],
                    "text": text,
                },
            )
            return [tool_call_output_item(call) for call in tool_calls]
        if body is not None:
            exhausted_message = repeated_unverified_agentic_completion_message(text, body, user_text)
            if exhausted_message:
                return [message_output_item(openai_id("msg"), exhausted_message)]
        return [message_output_item(openai_id("msg"), text)]
    if not tool_calls:
        tool_calls = fallback_sana_tool_calls(text, tools)
        source = "fallback"
    if not tool_calls and body is not None:
        tool_calls = generated_file_blocks_write_fallback(text, tools, body, user_text)
        source = "generated_file_blocks_write_fallback"
    if not tool_calls and body is not None:
        tool_calls = planned_file_read_fallback(text, tools, body, user_text)
        source = "planned_file_read_fallback"
    if not tool_calls and body is not None:
        exhausted_message = repeated_unverified_agentic_completion_message(text, body, user_text)
        if exhausted_message:
            return [message_output_item(openai_id("msg"), exhausted_message)]
    if not tool_calls and body is not None:
        tool_calls = unverified_agentic_completion_fallback(text, tools, body, user_text)
        source = "unverified_agentic_completion_fallback"
    if not tool_calls and body is not None:
        tool_calls = manual_file_creation_protocol_fallback(text, tools, body, user_text)
        source = "manual_file_creation_protocol_fallback"
    if not tool_calls and body is not None:
        tool_calls = missing_claimed_path_write_fallback(text, tools, body, user_text)
        source = "missing_claimed_path_write_fallback"
    if not tool_calls and body is not None:
        tool_calls = fake_completion_verification_fallback(text, tools, body, user_text)
        source = "fake_completion_verification_fallback"
    if not tool_calls and body is not None:
        tool_calls = deterministic_local_shell_fallback(text, tools, user_text)
        source = "deterministic_local_fallback"
    if not tool_calls and body is not None:
        if direct_repair_shell:
            shell_tool = preferred_shell_tool_name(tools) or "shell"
            tool_calls = [
                ParsedToolCall(
                    name=shell_tool,
                    namespace=None,
                    arguments=shell_tool_arguments(shell_tool, direct_repair_shell),
                    kind="function",
                    call_id=openai_id("call"),
                    item_id=openai_id("fc"),
                )
            ]
            source = "deterministic_file_repair_inspection_request"
    if not tool_calls and body is not None:
        if direct_workspace_shell:
            shell_tool = preferred_shell_tool_name(tools) or "shell"
            tool_calls = [
                ParsedToolCall(
                    name=shell_tool,
                    namespace=None,
                    arguments=shell_tool_arguments(shell_tool, direct_workspace_shell),
                    kind="function",
                    call_id=openai_id("call"),
                    item_id=openai_id("fc"),
                )
            ]
            source = "deterministic_workspace_inspection_request"
    if not tool_calls and body is not None:
        if direct_agentic_shell:
            shell_tool = preferred_shell_tool_name(tools) or "shell"
            tool_calls = [
                ParsedToolCall(
                    name=shell_tool,
                    namespace=None,
                    arguments=shell_tool_arguments(shell_tool, direct_agentic_shell),
                    kind="function",
                    call_id=openai_id("call"),
                    item_id=openai_id("fc"),
                )
            ]
            source = "deterministic_agentic_bootstrap_request"
    if tool_calls:
        debug_log(
            "converted sana text to tool call",
            {
                "source": source,
                "calls": [
                    {
                        "name": call.name,
                        "namespace": call.namespace,
                        "kind": call.kind,
                        "arguments": call.arguments,
                        "call_id": call.call_id,
                    }
                    for call in tool_calls
                ],
                "text": text,
            },
        )
        return [tool_call_output_item(call) for call in tool_calls]
    return [message_output_item(openai_id("msg"), text)]


def output_items_from_sana_result(
    result: SanaResult,
    tools: Any,
    body: dict[str, Any] | None = None,
    user_text: str | None = None,
) -> list[dict[str, Any]]:
    event_tool_calls = parse_sana_result_tool_calls(result, tools)
    if event_tool_calls:
        return output_items_from_sana_text(
            result.text,
            tools,
            body,
            user_text,
            preparsed_tool_calls=event_tool_calls,
            preparsed_source="sana_event_tool_call",
        )
    if body is not None and is_empty_tool_call_finish(body, result, user_text):
        shell_tool = preferred_shell_tool_name(tools)
        if shell_tool:
            command = (
                "Write-Output 'SANA_EMPTY_TOOL_CALLS_FINISH'; "
                "Write-Output 'Sana ended this turn with finish_reason=tool-calls, but no parseable Codex tool call was present in the streamed events.'; "
                "Write-Output 'Continue the same task by emitting explicit tool-call tags that match the provided Codex tool schema.'"
            )
            call = ParsedToolCall(
                name=shell_tool,
                namespace=None,
                arguments=shell_tool_arguments(shell_tool, command),
                kind="function",
                call_id=openai_id("call"),
                item_id=openai_id("fc"),
            )
            debug_log(
                "converted empty tool-calls finish to diagnostic tool call",
                {
                    "finish_reason": result.finish_reason,
                    "tool_call_event_count": len(result.tool_call_events or []),
                    "tool_call_event_samples": result.tool_call_events[:3] if result.tool_call_events else [],
                    "call_id": call.call_id,
                },
            )
            return [tool_call_output_item(call)]
    return output_items_from_sana_text(result.text, tools, body, user_text)


def tool_call_output_item(call: ParsedToolCall) -> dict[str, Any]:
    if call.kind == "custom":
        return {
            "id": call.item_id,
            "type": "custom_tool_call",
            "status": "completed",
            "call_id": call.call_id,
            "name": call.name,
            "input": call.arguments,
        }
    if call.kind == "local_shell":
        parsed_args = try_parse_json_object(call.arguments)
        command = parsed_args.get("command", [])
        if isinstance(command, str):
            command = [command]
        elif not isinstance(command, list):
            command = [str(command)]
        return {
            "id": call.item_id,
            "type": "local_shell_call",
            "status": "completed",
            "call_id": call.call_id,
            "action": {
                "type": "exec",
                "command": [str(part) for part in command],
                "timeout_ms": parsed_args.get("timeout_ms") or parsed_args.get("timeout"),
                "working_directory": parsed_args.get("working_directory") or parsed_args.get("workdir"),
                "env": parsed_args.get("env"),
                "user": parsed_args.get("user"),
            },
        }
    arguments = normalize_tool_call_arguments(call)
    item: dict[str, Any] = {
        "id": call.item_id,
        "type": "function_call",
        "status": "completed",
        "name": call.name,
        "arguments": arguments,
        "call_id": call.call_id,
    }
    if call.namespace:
        item["namespace"] = call.namespace
    return item


def try_parse_json_object(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def normalize_shell_command_parts(command: Any) -> list[str] | None:
    if isinstance(command, str):
        return ["powershell.exe", "-NoProfile", "-Command", normalize_powershell_single_quote_herestrings(command)]
    if not isinstance(command, list) or not command:
        return None
    parts = [str(part) for part in command]
    parts = [
        normalize_powershell_single_quote_herestrings(part)
        if index == len(parts) - 1 and looks_like_powershell_invocation(parts)
        else part
        for index, part in enumerate(parts)
    ]
    executable = parts[0].lower()
    if executable in {"pwd"}:
        return ["powershell.exe", "-NoProfile", "-Command", "Get-Location"]
    if executable in {"ls", "dir"}:
        flags = {part.lower() for part in parts[1:]}
        path_parts = [part for part in parts[1:] if not part.startswith("-")]
        target = path_parts[0] if path_parts else "."
        force = " -Force" if flags.intersection({"-a", "-la", "-al", "/a"}) else ""
        return ["powershell.exe", "-NoProfile", "-Command", f"Get-ChildItem -Path {json.dumps(target)}{force}"]
    if executable in {"cat", "type"} and len(parts) >= 2:
        target = " ".join(parts[1:])
        return ["powershell.exe", "-NoProfile", "-Command", f"Get-Content -Path {json.dumps(target)} -Encoding UTF8"]
    if executable == "find" and "-name" in parts:
        try:
            name = parts[parts.index("-name") + 1]
        except (ValueError, IndexError):
            name = "*"
        return ["powershell.exe", "-NoProfile", "-Command", f"Get-ChildItem -Path . -Recurse -Filter {json.dumps(name)}"]
    if executable not in {"powershell.exe", "powershell", "pwsh.exe", "pwsh"}:
        return parts
    if any(part.lower() == "-noprofile" for part in parts[1:]):
        return parts
    for index, part in enumerate(parts[1:], start=1):
        if part.lower() == "-command":
            return parts[:index] + ["-NoProfile"] + parts[index:]
    return parts


def looks_like_powershell_invocation(parts: list[str]) -> bool:
    if not parts:
        return False
    executable = parts[0].lower()
    return executable in {"powershell", "powershell.exe", "pwsh", "pwsh.exe"}


def normalize_powershell_single_quote_herestrings(script: str) -> str:
    if not script:
        return script
    script = re.sub(r"(@['\"])(?=\S)", r"\1\n", script)
    script = re.sub(
        r"\((?P<cond>\$[A-Za-z_][A-Za-z0-9_]*)\s*\?\s*(?P<yes>'[^'\r\n]*'|\"[^\"\r\n]*\")\s*:\s*(?P<no>'[^'\r\n]*'|\"[^\"\r\n]*\")\)",
        r"$(if (\g<cond>) { \g<yes> } else { \g<no> })",
        script,
    )
    if "@'" not in script or "'@" not in script:
        return script

    def replace_match(match: re.Match[str]) -> str:
        body = re.sub(r"''([^'\r\n]+?)''", r"'\1'", match.group("body"))
        return f"@'\n{body}\n'@"

    return re.sub(r"@'\r?\n(?P<body>.*?)\r?\n'@", replace_match, script, flags=re.DOTALL)


def normalize_tool_call_arguments(call: ParsedToolCall) -> str:
    if call.kind != "function":
        return call.arguments
    full_name = f"{call.namespace}.{call.name}" if call.namespace else call.name
    if full_name not in {"shell", "shell_command", "container.exec"}:
        return call.arguments
    parsed = try_parse_json_object(call.arguments)
    if not parsed and call.arguments.strip():
        return shell_tool_arguments(call.name, strip_code_fence(call.arguments))
    if not parsed:
        return call.arguments
    if full_name == "shell_command":
        command_value = parsed.get("command")
        if isinstance(command_value, list):
            command_value = " ".join(str(part) for part in command_value)
        if command_value is None:
            command_value = parsed.get("cmd") or parsed.get("input") or ""
        parsed["command"] = str(command_value)
        for key in ("workdir", "working_directory"):
            workdir = parsed.get(key)
            if isinstance(workdir, str) and workdir.strip().startswith(("/", "~")):
                parsed[key] = "."
        return json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))
    command = normalize_shell_command_parts(parsed.get("command"))
    if not command:
        return call.arguments
    parsed["command"] = command
    return json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))


def message_output_item(message_id: str, text: str, status: str = "completed") -> dict[str, Any]:
    return {
        "id": message_id,
        "type": "message",
        "status": status,
        "role": "assistant",
        "content": [
            {
                "type": "output_text",
                "text": text,
                "annotations": [],
            }
        ],
    }


def output_text_from_items(items: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for item in items:
        if item.get("type") != "message":
            continue
        for content in item.get("content") or []:
            if isinstance(content, dict) and content.get("type") == "output_text":
                parts.append(str(content.get("text") or ""))
    return "".join(parts)


def codex_tool_protocol_selftest() -> dict[str, Any]:
    tools = [
        {
            "type": "function",
            "name": "shell_command",
            "description": "Runs a PowerShell command.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
        {"type": "custom", "name": "apply_patch", "format": {"type": "freeform"}},
        {"type": "function", "name": "update_plan"},
        {
            "type": "namespace",
            "name": "functions",
            "tools": [{"type": "function", "name": "shell_command"}],
        },
    ]
    checks: list[dict[str, Any]] = []

    def record(name: str, calls: list[ParsedToolCall], expected_type: str = "function_call") -> None:
        ok = len(calls) == 1
        item: dict[str, Any] = {}
        if ok:
            item = tool_call_output_item(calls[0])
            ok = item.get("type") == expected_type and bool(item.get("call_id"))
            if item.get("type") == "function_call":
                ok = ok and isinstance(item.get("arguments"), str) and bool(item.get("name"))
            elif item.get("type") == "custom_tool_call":
                ok = ok and isinstance(item.get("input"), str) and bool(item.get("name"))
        checks.append(
            {
                "name": name,
                "ok": ok,
                "call_count": len(calls),
                "item_type": item.get("type"),
                "tool_name": item.get("name"),
                "call_id": item.get("call_id"),
            }
        )

    record(
        "xml_function_tool_call",
        parse_sana_tool_calls('<tool_call name="functions.shell_command">{"command":"Get-Location"}</tool_call>', tools),
    )
    record(
        "json_function_tool_call",
        parse_json_sana_tool_calls(
            '{"type":"function_call","name":"shell_command","arguments":{"command":"Get-Date"}}',
            tools,
        ),
    )
    record(
        "responses_output_function_call",
        parse_json_sana_tool_calls(
            json.dumps(
                {
                    "output": [
                        {
                            "type": "function_call",
                            "id": "fc_selftest",
                            "call_id": "call_selftest",
                            "name": "shell_command",
                            "arguments": '{"command":"Get-ChildItem -Force"}',
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            tools,
        ),
    )
    record(
        "responses_function_argument_deltas",
        parse_responses_stream_tool_calls(
            [
                {
                    "type": "response.output_item.added",
                    "item": {
                        "type": "function_call",
                        "id": "fc_delta",
                        "call_id": "call_delta",
                        "name": "shell_command",
                        "arguments": "",
                    },
                },
                {
                    "type": "response.function_call_arguments.delta",
                    "item_id": "fc_delta",
                    "call_id": "call_delta",
                    "delta": '{"command":"Get-Date"}',
                },
            ],
            tools,
        ),
    )
    record(
        "responses_custom_input_deltas",
        parse_responses_stream_tool_calls(
            [
                {
                    "type": "response.output_item.added",
                    "item": {
                        "type": "custom_tool_call",
                        "id": "ctc_delta",
                        "call_id": "call_custom_delta",
                        "name": "apply_patch",
                        "input": "",
                    },
                },
                {
                    "type": "response.custom_tool_call_input.delta",
                    "item_id": "ctc_delta",
                    "call_id": "call_custom_delta",
                    "delta": "*** Begin Patch\n*** End Patch\n",
                },
            ],
            tools,
        ),
        expected_type="custom_tool_call",
    )
    shell_only_tools = [
        {
            "type": "function",
            "name": "shell",
            "description": "Runs a shell command.",
            "parameters": {"type": "object", "properties": {"command": {"type": "array"}}},
        },
        {"type": "function", "name": "update_plan"},
    ]
    record(
        "shell_only_alias_resolution",
        parse_sana_tool_calls('<tool_call name="shell_command">{"command":"Get-Location"}</tool_call>', shell_only_tools),
    )
    shell_only_item = output_items_from_sana_text(
        '<tool_call name="shell">{"command":["powershell.exe","-NoProfile","-Command","Get-Date"]}</tool_call>',
        shell_only_tools,
    )[0]
    checks.append(
        {
            "name": "shell_only_output_shape",
            "ok": shell_only_item.get("type") == "function_call"
            and shell_only_item.get("name") == "shell"
            and isinstance(shell_only_item.get("arguments"), str),
            "item_type": shell_only_item.get("type"),
            "tool_name": shell_only_item.get("name"),
            "call_id": shell_only_item.get("call_id"),
        }
    )
    shell_only_adaptation = codex_tool_adaptation_for_prompt(shell_only_tools)
    checks.append(
        {
            "name": "shell_only_prompt_adaptation",
            "ok": "apply_patch is NOT listed" in shell_only_adaptation and 'name="shell"' in shell_only_adaptation,
        }
    )
    apply_patch_adaptation = codex_tool_adaptation_for_prompt(tools)
    checks.append(
        {
            "name": "apply_patch_prompt_adaptation",
            "ok": "freeform custom tool" in apply_patch_adaptation and 'name="apply_patch"' in apply_patch_adaptation,
        }
    )
    model_catalog = codex_models_response_for_sana(["claude-opus-4-7"])
    sana_model = next((model for model in model_catalog.get("models", []) if model.get("slug") == "sana"), {})
    checks.append(
        {
            "name": "codex_model_catalog_shape",
            "ok": isinstance(model_catalog.get("models"), list)
            and bool(model_catalog["models"])
            and sana_model.get("shell_type") == "shell_command"
            and sana_model.get("apply_patch_tool_type") == "freeform"
            and bool(sana_model.get("base_instructions")),
            "models_json": str(codex_models_json_path()) if codex_models_json_path() else None,
            "template": codex_model_template_slug(),
        }
    )

    response = make_response_object(
        response_id="resp_selftest",
        message_id="msg_selftest",
        model="sana",
        text="",
        output_items=[
            tool_call_output_item(
                ParsedToolCall(
                    name="shell_command",
                    arguments='{"command":"Get-Date"}',
                    kind="function",
                    call_id="call_response_shape",
                    item_id="fc_response_shape",
                )
            )
        ],
        finish_reason="tool_calls",
    )
    response_shape_ok = (
        response.get("object") == "response"
        and response.get("output", [{}])[0].get("type") == "function_call"
        and response.get("output", [{}])[0].get("call_id") == "call_response_shape"
    )
    checks.append({"name": "response_object_tool_shape", "ok": response_shape_ok})

    ok = all(check.get("ok") for check in checks)
    return {
        "ok": ok,
        "service": "sana2api",
        "code_version": SERVER_CODE_VERSION,
        "codex_cli_compatibility": {
            "wire_api": "responses",
            "events": [
                "response.output_item.done",
                "response.function_call_arguments.delta",
                "response.custom_tool_call_input.delta",
                "response.completed",
            ],
        },
        "checks": checks,
        "codex_skills_dir": str(codex_skills_dir()),
        "codex_skill_count": len(load_codex_skills()),
        "tool_call_event_limit": tool_call_event_limit(),
        "tools_prompt_cache_size": len(TOOLS_PROMPT_CACHE),
    }


def agentic_policy_for_prompt() -> str:
    return "\n".join(
        [
            "Autonomous task policy:",
            "1. Classify the user's request before acting: analysis-only, ready-to-execute, defaultable, needs-clarification, or blocked-by-external-secret.",
            "2. Ready-to-execute requests with a clear target path, file, project type, feature, or bug must use tools and proceed through inspect -> implement -> verify -> fix-if-needed -> final.",
            "3. Defaultable requests should not stall. If the user names a business domain but omits a stack, use conservative defaults: plain HTML/CSS/JS frontend, Node.js standard-library backend, JSON file or SQLite storage, README, and basic verification.",
            "4. If no directory is provided, create a clear folder under the current workspace; if a directory is provided, use it exactly.",
            "5. Too-vague requests such as 'build an awesome system' need one concise clarification question about the business/domain before tools are used.",
            "6. Requests requiring real API keys, payment accounts, OAuth credentials, SMS/email providers, deployment credentials, or production secrets must ask for the missing real-world details unless the user explicitly asks for placeholders or mock mode.",
            "7. Do not fabricate secrets. For placeholder/mock mode, create .env.example or documented placeholders and make the app run locally without real credentials.",
            "8. For dependency or port issues, inspect the environment, prefer built-in/low-dependency implementations, choose another free port when reasonable, and document the selected port.",
            "9. Final answers for implementation tasks must mention changed files, verification commands/results, and how to run the project.",
            f"10. {windows_path_safety_policy_for_prompt()}",
        ]
    )


def windows_path_safety_policy_for_prompt() -> str:
    return (
        "When the user provides a Windows path, treat only the path token as the path; do not append "
        "surrounding natural-language words. Before editing an existing file, verify it is a file with "
        "PathType Leaf. Never create a directory at a path that appears to be a file path, such as one "
        "ending in a common file extension, unless the user explicitly asks for that exact directory."
    )


def format_tool_for_prompt(tool: Any, index: int) -> str:
    if not isinstance(tool, dict):
        return f"{index}. {one_line(tool)}"

    name = tool.get("name") or tool.get("function", {}).get("name") or f"tool_{index}"
    tool_type = tool.get("type") or "function"
    if tool_type == "namespace":
        lines = [f"{index}. {name} (namespace)"]
        description = one_line(tool.get("description") or "")
        if description:
            lines.append(f"   Purpose: {description}")
        for nested_index, nested in enumerate(tool.get("tools") or [], start=1):
            if isinstance(nested, dict):
                nested_name = nested.get("name") or nested.get("function", {}).get("name") or f"tool_{nested_index}"
                nested_description = one_line(
                    nested.get("description") or nested.get("function", {}).get("description") or ""
                )
                suffix = f" - {nested_description}" if nested_description else ""
                lines.append(f"   - {name}.{nested_name}{suffix}")
        return "\n".join(lines)
    description = one_line(tool.get("description") or tool.get("function", {}).get("description") or "")
    parameters = tool.get("parameters") or tool.get("function", {}).get("parameters") or {}
    required = parameters.get("required") if isinstance(parameters, dict) else None
    properties = parameters.get("properties") if isinstance(parameters, dict) else None

    lines = [f"{index}. {name} ({tool_type})"]
    if description:
        lines.append(f"   Purpose: {description}")
    if tool_type == "custom" and isinstance(tool.get("format"), dict):
        custom_format = tool["format"]
        syntax = one_line(custom_format.get("syntax") or custom_format.get("type") or "")
        if syntax:
            lines.append(f"   Freeform input syntax: {syntax}")
    if required:
        lines.append(f"   Required arguments: {', '.join(str(item) for item in required)}")
    if isinstance(properties, dict) and properties:
        lines.append("   Arguments:")
        for arg_name, arg_meta in properties.items():
            if isinstance(arg_meta, dict):
                arg_type = arg_meta.get("type") or "any"
                arg_description = one_line(arg_meta.get("description") or "")
                suffix = f" - {arg_description}" if arg_description else ""
                lines.append(f"   - {arg_name} ({arg_type}){suffix}")
            else:
                lines.append(f"   - {arg_name}")
    return "\n".join(lines)


def compact_tool_for_prompt(tool: Any, index: int) -> str:
    if not isinstance(tool, dict):
        return f"{index}. {one_line(tool, 160)}"
    name = tool.get("name") or tool.get("function", {}).get("name") or f"tool_{index}"
    tool_type = tool.get("type") or "function"
    if tool_type == "namespace":
        lines = [f"{index}. {name} (namespace)"]
        description = one_line(tool.get("description") or "", prompt_tool_description_limit())
        if description:
            lines.append(f"   Purpose: {description}")
        nested_names: list[str] = []
        for nested_index, nested in enumerate(tool.get("tools") or [], start=1):
            if not isinstance(nested, dict):
                continue
            nested_name = nested.get("name") or nested.get("function", {}).get("name") or f"tool_{nested_index}"
            nested_names.append(str(nested_name))
        if nested_names:
            lines.append(f"   Tools: {', '.join(nested_names)}")
        return "\n".join(lines)
    description = one_line(
        tool.get("description") or tool.get("function", {}).get("description") or "",
        prompt_tool_description_limit(),
    )
    lines = [f"{index}. {name} ({tool_type})"]
    if description:
        lines.append(f"   Purpose: {description}")
    if tool_type == "custom" and isinstance(tool.get("format"), dict):
        custom_format = tool["format"]
        syntax = one_line(custom_format.get("syntax") or custom_format.get("type") or "", 120)
        if syntax:
            lines.append(f"   Freeform input syntax: {syntax}")
    parameters = tool.get("parameters") or tool.get("function", {}).get("parameters") or {}
    required = parameters.get("required") if isinstance(parameters, dict) else None
    if required:
        lines.append(f"   Required arguments: {', '.join(str(item) for item in required)}")
    if isinstance(parameters, dict):
        properties = parameters.get("properties")
        if isinstance(properties, dict) and properties:
            lines.append("   Arguments:")
            arg_limit = prompt_tool_arguments_limit()
            for arg_index, (arg_name, arg_meta) in enumerate(properties.items(), start=1):
                if arg_limit and arg_index > arg_limit:
                    lines.append(f"   - ... <omitted {len(properties) - arg_limit} arguments>")
                    break
                if isinstance(arg_meta, dict):
                    arg_type = arg_meta.get("type") or "any"
                    arg_description = one_line(arg_meta.get("description") or "", 120)
                    suffix = f" - {arg_description}" if arg_description else ""
                    lines.append(f"   - {arg_name} ({arg_type}){suffix}")
                else:
                    lines.append(f"   - {arg_name}")
    return "\n".join(lines)


def full_tools_for_prompt(tools: Any) -> str:
    if not isinstance(tools, list) or not tools:
        return ""
    shell_tool = preferred_shell_tool_name(tools)
    tool_names = tool_names_for_prompt(tools)
    tool_names_text = ", ".join(tool_names) if tool_names else "(none)"
    lines = [
        "You have access to client-side tools that will be executed outside Sana.",
        "When a request needs local files, terminal commands, search, edits, or any other tool, you MUST call a tool.",
        agentic_policy_for_prompt(),
        "Codex CLI tool-call protocol rules:",
        f"- Use ONLY these client tool names exactly as written: {tool_names_text}.",
        "- Do NOT use Sana/internal/document tools such as update-doc-tool, update_document, canmore, artifacts, or any hidden tool.",
        "- When a tool is needed, the assistant message must contain ONLY tool-call tags; no prose, no Markdown fences, no bullet list, no explanation before or after.",
        "- Function tool-call syntax is exactly: <tool_call name=\"ToolName\">{\"arg\":\"value\"}</tool_call>",
        "- Custom/freeform tool-call syntax is exactly: <custom_tool_call name=\"ToolName\">raw tool input</custom_tool_call>",
        "- The JSON inside <tool_call> must be strict valid JSON: double-quoted keys/strings, no comments, no trailing commas, and it must match the tool schema.",
        "- Do not output OpenAI Responses API objects like {\"type\":\"function_call\"}; output the XML-like tags above so the proxy can convert them for Codex CLI.",
        "- If multiple tools are needed, output multiple sibling tool_call tags in the same assistant message.",
        "- After tool results are returned, continue with more tool_call tags until the requested work is applied and verified; only then provide a normal final answer.",
        "For implementation tasks such as creating a project, generating files, editing code, running tests, or fixing bugs, act as an autonomous coding agent: inspect the workspace, make the necessary file changes with tools, run a basic verification command, and only then give the final answer.",
        "Do not stop at a plan for implementation tasks. Plans are useful only as internal reasoning; the external response must be tool calls until the requested work is done or a real blocker is found.",
        "After the workspace has been inspected, do not emit tiny incremental setup-only commands such as creating directories alone. Batch the full implementation into as few tool calls as practical: create directories, write all required files, and run verification in the same shell_command/shell turn when safe.",
        "For small or medium projects, prefer one PowerShell script tool call that writes all files and verifies them, instead of waiting for a new model round after each file.",
        "Do not say that you cannot access the filesystem, terminal, workspace, or local machine when a relevant tool is listed.",
        "Do not tell the user to run a command manually. Call the shell tool instead.",
        "The client environment is Windows PowerShell. Shell commands must use PowerShell syntax only.",
        "Assume Windows PowerShell 5.1 compatibility: do not use PowerShell 7-only ternary expressions like `$ok ? 'yes' : 'no'`.",
        "Do not use bash/Linux-only syntax such as /home/user, mkdir -p, cat <<EOF heredocs, touch, chmod, or rm -rf.",
        "Do not use Unix filter commands or aliases such as tail, head, grep, sed, or awk; use PowerShell cmdlets such as Select-Object -Last, Select-String, and ForEach-Object.",
        "For creating files in shell_command, prefer New-Item plus Set-Content or [IO.File]::WriteAllText with UTF-8 content.",
        "If you use PowerShell here-strings, the opener @' or @\" and the closer '@ or \"@ must each be alone on their own line.",
        "Available tools:",
    ]
    adaptation = codex_tool_adaptation_for_prompt(tools)
    if adaptation:
        lines.insert(-1, adaptation)
    if shell_tool == "shell_command":
        lines.insert(
            -1,
            'For shell_command, use {"command":"Get-ChildItem -Force","workdir":"."}.',
        )
    elif shell_tool:
        lines.insert(
            -1,
            f'For {shell_tool}, use {{"command":["powershell.exe","-NoProfile","-Command","Get-ChildItem -Force"],"workdir":"."}}.',
        )
    for index, tool in enumerate(tools, start=1):
        lines.append(format_tool_for_prompt(tool, index))
    return "\n\n".join(lines)


def compact_initial_tools_for_prompt(tools: Any) -> str:
    if not isinstance(tools, list) or not tools:
        return ""
    shell_tool = preferred_shell_tool_name(tools)
    tool_names = tool_names_for_prompt(tools)
    tool_names_text = ", ".join(tool_names) if tool_names else "(none)"
    lines = [
        "You have access to client-side tools executed outside Sana.",
        f"Use ONLY these exact client tool names: {tool_names_text}.",
        "Autonomous workflow: classify the request, inspect with tools when needed, implement, verify, fix if needed, then final.",
        "If a request needs local files, terminal commands, search, edits, or verification, emit tool calls instead of manual instructions.",
        "Tool-call-only turn rule: when calling tools, output only tool-call tags and no prose.",
        "Function syntax: <tool_call name=\"ToolName\">{\"arg\":\"value\"}</tool_call>",
        "Custom/freeform syntax: <custom_tool_call name=\"ToolName\">raw input</custom_tool_call>",
        "Tool-call JSON must be strict valid JSON matching the listed schema summary.",
        "Do not use Sana/internal/document tools such as update-doc-tool, update_document, canmore, artifacts, or hidden tools.",
        "Use Windows PowerShell syntax for shell commands; prefer practical batching after inspection.",
        windows_path_safety_policy_for_prompt(),
    ]
    adaptation = codex_tool_adaptation_for_prompt(tools)
    if adaptation:
        lines.append(adaptation)
    if shell_tool == "shell_command":
        lines.append('For shell_command, use {"command":"Get-ChildItem -Force","workdir":"."}.')
    elif shell_tool:
        lines.append(
            f'For {shell_tool}, use {{"command":["powershell.exe","-NoProfile","-Command","Get-ChildItem -Force"],"workdir":"."}}.'
        )
    lines.append("Available tools:")
    for index, tool in enumerate(tools, start=1):
        lines.append(compact_tool_for_prompt(tool, index))
    return "\n\n".join(lines)


def tools_for_prompt(tools: Any) -> str:
    if not isinstance(tools, list) or not tools:
        return ""
    cache_key = (
        prompt_tools_detail_mode(),
        fast_json_fingerprint(tools),
        prompt_tool_description_limit(),
        prompt_tool_arguments_limit(),
        prompt_metadata_limit(),
    )
    with TOOLS_PROMPT_CACHE_LOCK:
        cached = TOOLS_PROMPT_CACHE.get(cache_key)
        if cached is not None:
            return cached
    if prompt_tools_detail_mode() == "full":
        text = full_tools_for_prompt(tools)
    else:
        text = compact_initial_tools_for_prompt(tools)
    with TOOLS_PROMPT_CACHE_LOCK:
        if len(TOOLS_PROMPT_CACHE) >= tools_prompt_cache_limit():
            TOOLS_PROMPT_CACHE.clear()
        TOOLS_PROMPT_CACHE[cache_key] = text
    return text


def tools_signature(tools: Any) -> str:
    if not isinstance(tools, list):
        return ""
    return fast_json_fingerprint(tools)


def clone_tools(tools: Any) -> Any | None:
    if not isinstance(tools, list):
        return None
    try:
        return json.loads(json.dumps(tools, ensure_ascii=False))
    except (TypeError, ValueError):
        return tools


def tool_names_for_prompt(tools: Any) -> list[str]:
    names: list[str] = []
    if not isinstance(tools, list):
        return names
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        tool_type = str(tool.get("type") or "function")
        if tool_type == "namespace":
            namespace = str(tool.get("name") or "")
            for nested in tool.get("tools") or []:
                if not isinstance(nested, dict):
                    continue
                nested_name = nested.get("name") or nested.get("function", {}).get("name")
                if nested_name:
                    names.append(f"{namespace}.{nested_name}" if namespace else str(nested_name))
            continue
        name = tool.get("name") or tool.get("function", {}).get("name")
        if name:
            names.append(str(name))
    return names


def compact_tools_for_prompt(tools: Any) -> str:
    if not isinstance(tools, list) or not tools:
        return ""
    cache_key = (
        "compact_summary",
        fast_json_fingerprint(tools),
        prompt_tool_description_limit(),
        prompt_tool_arguments_limit(),
        prompt_metadata_limit(),
    )
    with TOOLS_PROMPT_CACHE_LOCK:
        cached = TOOLS_PROMPT_CACHE.get(cache_key)
        if cached is not None:
            return cached
    lines = ["Available client tools this turn:"]
    for index, tool in enumerate(tools, start=1):
        lines.append(compact_tool_for_prompt(tool, index))
    text = "\n".join(lines)
    with TOOLS_PROMPT_CACHE_LOCK:
        if len(TOOLS_PROMPT_CACHE) >= tools_prompt_cache_limit():
            TOOLS_PROMPT_CACHE.clear()
        TOOLS_PROMPT_CACHE[cache_key] = text
    return text


def compact_tool_names_for_prompt(tools: Any) -> str:
    names = tool_names_for_prompt(tools)
    if not names:
        return ""
    return "Available client tool names this turn: " + ", ".join(names)


def initial_context_for_prompt(body: dict[str, Any]) -> str:
    sections: list[str] = []
    initial_mode = prompt_initial_context_mode()

    instructions = body.get("instructions")
    if instructions:
        if initial_mode == "full":
            instruction_text = content_to_text(instructions)
        else:
            instruction_text = compact_instructions_for_prompt(instructions)
        if instruction_text:
            label = "Instructions" if initial_mode == "full" else "Instructions (compact)"
            sections.append(f"{label}:\n{instruction_text}")

    tools_section = tools_for_prompt(body.get("tools"))
    if tools_section:
        sections.append(tools_section)

    skills_section = codex_skills_for_prompt(latest_user_text_from_request(body))
    if skills_section:
        sections.append(skills_section)

    for key in (
        "tool_choice",
        "parallel_tool_calls",
        "mcp",
        "mcp_servers",
        "tool_resources",
    ):
        if key in body and body[key] not in (None, [], {}):
            value_text = json_for_prompt(body[key])
            if initial_mode != "full":
                value_text = bounded_text(value_text, prompt_metadata_limit())
            sections.append(f"{key}:\n{value_text}")

    return "\n\n".join(sections)


def detailed_light_context_for_prompt(body: dict[str, Any]) -> str:
    sections: list[str] = []
    tools = body.get("tools")
    tools_summary = compact_tools_for_prompt(tools)
    if tools_summary:
        sections.append(
            "Continue using the established tool protocol for this conversation. "
            "When a tool is needed, output only Codex CLI tool-call tags.\n"
            f"{tools_summary}\n"
            "Use only those exact names. Do not use Sana/internal/document tools such as update-doc-tool, update_document, canmore, or artifacts.\n"
            "Function tool-call format: <tool_call name=\"ToolName\">{\"arg\":\"value\"}</tool_call>\n"
            "The tag body must be strict valid JSON matching the tool schema. Do not output raw Responses API function_call objects.\n"
            f"{codex_tool_adaptation_for_prompt(tools)}\n"
            f"{windows_path_safety_policy_for_prompt()}"
        )
    skills_section = codex_skills_for_prompt(latest_user_text_from_request(body))
    if skills_section:
        sections.append(skills_section)
    for key in ("tool_choice", "parallel_tool_calls"):
        if key in body and body[key] not in (None, [], {}):
            sections.append(f"{key}:\n{bounded_text(json_for_prompt(body[key]), prompt_metadata_limit())}")
    return "\n\n".join(sections)


def minimal_light_context_for_prompt(body: dict[str, Any]) -> str:
    sections: list[str] = []
    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        mode = continuation_protocol_mode()
        if mode == "names":
            tool_names_text = compact_tool_names_for_prompt(tools)
            if tool_names_text:
                sections.append(
                    f"{CONTINUATION_PROTOCOL_UNCHANGED_MARKER}\n"
                    f"{tool_names_text}\n"
                    "Use only those exact names and the previously provided schemas. "
                    "When a tool is needed, output only Codex CLI tool-call tags with strict valid JSON."
                )
        else:
            sections.append(
                f"{CONTINUATION_PROTOCOL_UNCHANGED_MARKER}\n"
                "Use the exact client tool names and schemas already provided for this conversation. "
                "When a tool is needed, output only Codex CLI tool-call tags with strict valid JSON. "
                "Do not use Sana/internal/document tools."
            )
    for key in ("tool_choice", "parallel_tool_calls"):
        if key in body and body[key] not in (None, [], {}):
            sections.append(f"{key}:\n{bounded_text(json_for_prompt(body[key]), prompt_metadata_limit())}")
    return "\n\n".join(sections)


def light_context_for_prompt(body: dict[str, Any]) -> str:
    mode = continuation_protocol_mode()
    if mode == "compact":
        return detailed_light_context_for_prompt(body)
    return minimal_light_context_for_prompt(body)


def detailed_tool_result_context_for_prompt(body: dict[str, Any], previous_latest_user_text: str | None = None) -> str:
    sections: list[str] = [
        "Continue using the existing tool protocol for this conversation.",
        agentic_policy_for_prompt(),
        "Codex CLI can execute only the client tools listed in this turn. Use XML-like tool-call tags, not Sana/internal/document tools.",
        "When more work is needed, output only <tool_call name=\"ToolName\">{...valid JSON...}</tool_call> tags with exact client tool names.",
        "The next content block contains real executed tool results from the client environment. Treat it as authoritative context.",
        "Do not claim that local filesystem or terminal access is unavailable if the executed tool result already contains that data.",
        "If the original user request is analysis-only, answer directly when the executed output is enough.",
        "If the original user request asks you to create, generate, implement, edit, adapt, fix, or run something, continue emitting tool calls until the work has actually been applied and basically verified.",
        "Do not merely describe a plan. Emit another tool call when information, edits, commands, or verification are still needed.",
    ]
    user_text = latest_user_text_from_request(body) or previous_latest_user_text
    if should_use_stepwise_agentic_mode(None, user_text):
        sections.append(
            "Stepwise agentic mode is active for this larger request. Treat the latest tool output as one completed local stage. "
            "Choose only the next small phase, emit one practical batch of tool calls for that phase, then wait for the next tool result. "
            "Do not try to solve the entire request in one long response."
        )
    light_context = light_context_for_prompt(body)
    if light_context:
        sections.append(light_context)
    return "\n\n".join(sections)


def minimal_tool_result_context_for_prompt(body: dict[str, Any], previous_latest_user_text: str | None = None) -> str:
    sections: list[str] = [
        TOOL_RESULT_CONTEXT_MARKER,
        "Treat the executed tool output below as authoritative. "
        "If more local work is needed, output only Codex CLI tool-call tags using the established protocol. "
        "If the output is enough, answer briefly.",
    ]
    user_text = latest_user_text_from_request(body) or previous_latest_user_text
    if should_use_stepwise_agentic_mode(None, user_text):
        sections.append(
            "Stepwise mode: choose only the next practical phase and wait for the next tool result."
        )
    return "\n\n".join(sections)


def tool_result_context_for_prompt(body: dict[str, Any], previous_latest_user_text: str | None = None) -> str:
    if tool_result_context_mode() == "compact":
        return detailed_tool_result_context_for_prompt(body, previous_latest_user_text)
    return minimal_tool_result_context_for_prompt(body, previous_latest_user_text)


def input_item_text(item: Any, tool_names_by_call_id: dict[str, str] | None = None) -> str:
    if isinstance(item, str):
        return item
    if not isinstance(item, dict):
        return str(item)
    tool_names_by_call_id = tool_names_by_call_id or {}
    item_type = item.get("type")
    if item_type in {"function_call", "custom_tool_call"}:
        name = item.get("name") or "tool"
        call_id = item.get("call_id") or item.get("id") or ""
        tool_input = item.get("arguments") if item_type == "function_call" else item.get("input")
        if isinstance(tool_input, (dict, list)):
            tool_input = json_for_prompt(tool_input)
        return f"Tool call requested: {name} ({call_id})\n{tool_input or ''}".strip()
    if item_type in {"function_call_output", "custom_tool_call_output"}:
        call_id = item.get("call_id") or ""
        name = tool_names_by_call_id.get(str(call_id), "tool")
        output = format_tool_output_for_prompt(item.get("output"))
        return (
            f"Executed tool result for {name} ({call_id}). "
            "This is real tool output from the client environment and must be treated as ground truth.\n"
            f"{output}"
        ).strip()
    if item_type == "local_shell_call":
        call_id = item.get("call_id") or item.get("id") or ""
        return f"Tool call requested: local_shell ({call_id})\n{json_for_prompt(item.get('action') or {})}"
    return content_to_text(item.get("content", item.get("text", item.get("input"))))


def tool_call_names_by_call_id(input_value: Any) -> dict[str, str]:
    names: dict[str, str] = {}
    if not isinstance(input_value, list):
        return names
    for item in input_value:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type in {"function_call", "custom_tool_call"}:
            call_id = item.get("call_id")
            name = item.get("name")
            if call_id and name:
                names[str(call_id)] = str(name)
        elif item_type == "local_shell_call":
            call_id = item.get("call_id") or item.get("id")
            if call_id:
                names[str(call_id)] = "local_shell"
    return names


def find_latest_user_text(input_value: Any) -> str | None:
    if not isinstance(input_value, list):
        return None
    tool_names = tool_call_names_by_call_id(input_value)
    for item in reversed(input_value):
        if isinstance(item, dict) and item.get("role") == "user":
            text = input_item_text(item, tool_names).strip()
            if text:
                return text
    return None


def find_latest_tool_exchange_text(input_value: Any) -> str | None:
    if not isinstance(input_value, list):
        return None
    tool_names = tool_call_names_by_call_id(input_value)
    items: list[str] = []
    seen_tool_output = False
    for item in reversed(input_value):
        if not isinstance(item, dict):
            if seen_tool_output:
                break
            continue
        item_type = item.get("type")
        if not seen_tool_output and item.get("role") == "user":
            return None
        if item_type in {"function_call_output", "custom_tool_call_output"}:
            seen_tool_output = True
            text = input_item_text(item, tool_names)
            if text:
                items.append(text)
            continue
        if seen_tool_output and item_type in {"function_call", "custom_tool_call", "local_shell_call"}:
            text = input_item_text(item, tool_names)
            if text:
                items.append(text)
            continue
        if seen_tool_output:
            break
    if not seen_tool_output:
        return None
    text = "\n\n".join(reversed(items)).strip()
    if not text:
        return None
    text = compact_tool_exchange_text(text)
    return (
        "A tool has already been executed successfully by the client. "
        "Use the executed tool result below as authoritative context. "
        "Do not claim that you cannot access the local machine or filesystem if the result already contains that data.\n\n"
        f"{text}"
    )


TOOL_RESULT_CONTRADICTION_PATTERNS = (
    "python sandbox cannot access",
    "sandbox cannot access",
    "cannot access the local",
    "cannot directly access",
    "unable to access the local",
    "can't access the local",
    "cannot read local files",
    "local filesystem is unavailable",
    "无法访问本地",
    "无法直接访问",
    "不能直接访问",
    "独立的沙箱",
    "隔离环境",
    "沙箱无法访问",
)


def contradictory_tool_result_reply(text: str) -> bool:
    normalized = " ".join(str(text or "").lower().split())
    if not normalized:
        return False
    return any(pattern in normalized for pattern in TOOL_RESULT_CONTRADICTION_PATTERNS)


def agentic_completion_claim(text: str) -> bool:
    normalized = normalize_text_for_match(text)
    if not normalized:
        return False
    completion_markers = (
        "\u5df2\u5b8c\u6210",
        "\u521b\u5efa\u5b8c\u6210",
        "\u5df2\u521b\u5efa",
        "\u5df2\u5b9e\u73b0",
        "\u5df2\u4fee\u6539",
        "\u5df2\u5199\u5165",
        "\u9a8c\u8bc1\u901a\u8fc7",
        "\u6d4b\u8bd5\u901a\u8fc7",
        "completed",
        "created",
        "implemented",
        "verified",
        "tests passed",
    )
    return any(marker in normalized for marker in completion_markers)


def should_retry_after_tool_result(body: dict[str, Any], text: str, prompt: str | None = None) -> bool:
    if sana_first_protocol_only_retry_enabled():
        return False
    input_value = request_input_value(body)
    if not isinstance(input_value, list):
        return False
    if not find_latest_tool_exchange_text(input_value):
        return False
    if parse_sana_tool_calls(text, body.get("tools")) or parse_json_sana_tool_calls(text, body.get("tools")):
        return False
    user_text = prompt or latest_user_text_from_request(body) or ""
    if looks_like_planned_file_read(text):
        return True
    if looks_like_agentic_execution_request(user_text) and looks_like_manual_file_creation_reply(text):
        return True
    return contradictory_tool_result_reply(text)


def retry_prompt_for_tool_result(original_prompt: str) -> str:
    correction = (
        "Correction for this same turn:\n"
        "A previous draft for this turn ignored or contradicted real executed tool output from the client environment.\n"
        "Discard that draft completely.\n"
        "Retry from the same parent message.\n"
        "Use the executed tool results already included below as authoritative facts.\n"
        "Do not claim sandbox, filesystem, terminal, or local-machine access limitations unless the tool result itself shows that failure.\n"
        "Do not narrate a plan to inspect files that have already been listed or included in the executed output.\n"
        "Do not answer with manual copy/save instructions for implementation tasks.\n"
        "If the available tool result already answers the user, answer directly.\n"
        "If the original user request asks you to create, generate, implement, edit, adapt, fix, or run something, do not answer with a status-only message after inspection. Emit tool-call tags that actually create or modify files, run commands, and verify the result.\n"
        "Do not use Sana-only/internal tools. Use only the client tools listed in the prompt, especially shell/shell_command when filesystem work is needed.\n"
        "The client shell is Windows PowerShell, so any follow-up shell commands must use PowerShell syntax, not bash/Linux syntax.\n"
        "For project creation, avoid one-command-at-a-time progress such as only making directories. Batch file creation and verification into as few PowerShell tool calls as practical.\n"
        "If more information, edits, commands, or verification are needed, emit only tool-call tags.\n"
    )
    return f"{correction}\n\nRetry context:\n{original_prompt}"


def find_output_item_ids(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        item_id = value.get("id")
        if isinstance(item_id, str):
            yield item_id
        for child in value.values():
            yield from find_output_item_ids(child)
    elif isinstance(value, list):
        for item in reversed(value):
            yield from find_output_item_ids(item)


def prompt_context_mode(
    body: dict[str, Any],
    *,
    include_initial_context: bool,
    has_tool_exchange: bool,
    previous_tools_signature: str | None,
) -> str:
    current_tools_signature = tools_signature(body.get("tools"))
    if include_initial_context:
        return "full"
    if current_tools_signature != (previous_tools_signature or ""):
        return "full"
    if has_tool_exchange:
        return "tool_result"
    return "light"


def effective_tools_for_request(body: dict[str, Any], context: ResponseContext) -> Any | None:
    current_tools = body.get("tools")
    if isinstance(current_tools, list) and current_tools:
        return current_tools
    if isinstance(context.previous_tools, list) and context.previous_tools:
        return context.previous_tools
    return current_tools if isinstance(current_tools, list) else None


def body_with_effective_tools(body: dict[str, Any], context: ResponseContext) -> dict[str, Any]:
    effective_tools = effective_tools_for_request(body, context)
    if effective_tools is None or body.get("tools") is effective_tools:
        return body
    merged = dict(body)
    merged["tools"] = effective_tools
    return merged


def extract_prompt(
    body: dict[str, Any],
    *,
    include_initial_context: bool = True,
    latest_user_only: bool = False,
    previous_tools_signature: str | None = None,
    previous_latest_user_text: str | None = None,
) -> str:
    input_value = request_input_value(body)
    latest_tool_exchange_text: str | None = None
    latest_user_text_for_facts: str | None = None

    if isinstance(input_value, str):
        prompt = input_value
        latest_user_text_for_facts = input_value.strip() or None
    elif isinstance(input_value, list):
        tool_names = tool_call_names_by_call_id(input_value)
        latest_user_text = find_latest_user_text(input_value)
        latest_user_text_for_facts = latest_user_text or previous_latest_user_text
        latest_tool_exchange_text = find_latest_tool_exchange_text(input_value)
        if latest_user_only and latest_tool_exchange_text:
            if latest_user_text:
                prompt = f"Original user request:\n{latest_user_text}\n\nTool exchange:\n{latest_tool_exchange_text}"
            elif previous_latest_user_text:
                prompt = (
                    f"Original user request:\n{previous_latest_user_text}\n\n"
                    f"Tool exchange:\n{latest_tool_exchange_text}"
                )
            else:
                prompt = latest_tool_exchange_text
        elif latest_user_only and latest_user_text:
            prompt = latest_user_text
        else:
            lines: list[str] = []
            for item in input_value:
                text = input_item_text(item, tool_names)
                if not text:
                    continue
                role = item.get("role") if isinstance(item, dict) else None
                lines.append(f"{role}: {text}" if role else text)
            prompt = "\n\n".join(lines)
    else:
        prompt = content_to_text(input_value)
        latest_user_text_for_facts = prompt.strip() or None

    request_facts = request_facts_for_prompt(latest_user_text_for_facts)
    if request_facts:
        prompt = f"{request_facts}\n\nUser request:\n{prompt}"

    context_mode = prompt_context_mode(
        body,
        include_initial_context=include_initial_context,
        has_tool_exchange=bool(latest_tool_exchange_text),
        previous_tools_signature=previous_tools_signature,
    )
    if context_mode == "full":
        context_text = initial_context_for_prompt(body)
    elif context_mode == "tool_result":
        context_text = tool_result_context_for_prompt(body, previous_latest_user_text)
    else:
        context_text = light_context_for_prompt(body)
    if context_text:
        label = "Conversation" if context_mode == "full" else "Current turn"
        prompt = f"{context_text}\n\n{label}:\n{prompt}"
    if debug_enabled():
        debug_log(
            "prompt context mode",
            {
                "mode": context_mode,
                "include_initial_context": include_initial_context,
                "has_tool_exchange": bool(latest_tool_exchange_text) if isinstance(input_value, list) else False,
                "tools_changed": tools_signature(body.get("tools")) != (previous_tools_signature or ""),
            },
        )

    prompt = prompt.strip()
    if not prompt:
        raise ProxyError(400, "Missing required field: input", "invalid_request_error")
    return prompt


def list_from_body(body: dict[str, Any], key: str) -> list[str]:
    value = body.get(key)
    if value is None:
        metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
        value = metadata.get(key)
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def intent_from_body(body: dict[str, Any]) -> str | None:
    value = body_value(body, "sana_intent", "intent_type")
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def body_web_search_enabled(body: dict[str, Any]) -> bool:
    sana_web_search = body_value(body, "sana_web_search")
    if sana_web_search is not None:
        return parse_bool(sana_web_search, default=True)
    web_search = body_value(body, "web_search")
    if web_search is not None:
        return parse_bool(web_search, default=True)
    for tool in body.get("tools") or []:
        if isinstance(tool, dict) and str(tool.get("type", "")).startswith("web_search"):
            return True
    return parse_bool(os.environ.get("SANA_WEB_SEARCH"), default=False)


def send_sana_with_retry(
    client: SanaClient,
    *,
    context: ResponseContext,
    body: dict[str, Any],
    prompt: str,
) -> tuple[SanaResult, bool]:
    request_kwargs = sana_request_kwargs(context=context, body=body, prompt=prompt)
    result = client.send_message(**request_kwargs)
    if should_retry_empty_tool_call_finish(body, result, prompt):
        retry_prompt = retry_prompt_for_empty_tool_call_finish(prompt)
        debug_log(
            "retrying sana after empty tool-calls finish",
            {
                "chat_id": context.chat_id,
                "parent_message_id": context.parent_message_id,
                "finish_reason": result.finish_reason,
                "first_text": result.text,
                "tool_call_event_count": len(result.tool_call_events or []),
            },
        )
        retry_kwargs = dict(request_kwargs)
        retry_kwargs["prompt"] = retry_prompt
        retry_result = client.send_message(**retry_kwargs)
        return retry_result, True
    if should_retry_setup_only_tool_calls(body, result.text, prompt):
        retry_prompt = retry_prompt_for_setup_only_tool_calls(prompt)
        debug_log(
            "retrying sana after setup-only tool calls",
            {
                "chat_id": context.chat_id,
                "parent_message_id": context.parent_message_id,
                "first_text": result.text,
            },
        )
        retry_kwargs = dict(request_kwargs)
        retry_kwargs["prompt"] = retry_prompt
        retry_result = client.send_message(**retry_kwargs)
        return retry_result, True
    if should_retry_minimal_continuation_protocol(body, result, prompt):
        retry_prompt = retry_prompt_for_minimal_continuation_protocol(body, prompt)
        debug_log(
            "retrying sana with detailed continuation protocol",
            {
                "chat_id": context.chat_id,
                "parent_message_id": context.parent_message_id,
                "first_text": result.text,
            },
        )
        retry_kwargs = dict(request_kwargs)
        retry_kwargs["prompt"] = retry_prompt
        retry_result = client.send_message(**retry_kwargs)
        return retry_result, True
    if should_retry_minimal_tool_result_context(body, result, prompt):
        retry_prompt = retry_prompt_for_minimal_tool_result_context(body, prompt)
        debug_log(
            "retrying sana with detailed tool-result context",
            {
                "chat_id": context.chat_id,
                "parent_message_id": context.parent_message_id,
                "first_text": result.text,
            },
        )
        retry_kwargs = dict(request_kwargs)
        retry_kwargs["prompt"] = retry_prompt
        retry_result = client.send_message(**retry_kwargs)
        return retry_result, True
    if should_retry_sana_first_missing_tool_call(body, result, prompt):
        retry_prompt = retry_prompt_for_sana_first_missing_tool_call(body, prompt)
        debug_log(
            "retrying sana for explicit tool decision",
            {
                "chat_id": context.chat_id,
                "parent_message_id": context.parent_message_id,
                "first_text": result.text,
                "finish_reason": result.finish_reason,
            },
        )
        retry_kwargs = dict(request_kwargs)
        retry_kwargs["prompt"] = retry_prompt
        retry_result = client.send_message(**retry_kwargs)
        return retry_result, True
    if not should_retry_after_tool_result(body, result.text, prompt):
        return result, False
    retry_prompt = retry_prompt_for_tool_result(prompt)
    debug_log(
        "retrying sana after contradictory tool-result reply",
        {
            "chat_id": context.chat_id,
            "parent_message_id": context.parent_message_id,
            "first_text": result.text,
        },
    )
    retry_kwargs = dict(request_kwargs)
    retry_kwargs["prompt"] = retry_prompt
    retry_result = client.send_message(**retry_kwargs)
    return retry_result, True


def sana_request_kwargs(
    *,
    context: ResponseContext,
    body: dict[str, Any],
    prompt: str,
) -> dict[str, Any]:
    return {
        "chat_id": context.chat_id,
        "prompt": prompt,
        "web_search": body_web_search_enabled(body),
        "model": context.model or None,
        "parent_message_id": context.parent_message_id,
        "intent_type": intent_from_body(body),
        "asset_ids": list_from_body(body, "asset_ids"),
        "teamspace_ids": list_from_body(body, "teamspace_ids"),
        "source_type_groups": list_from_body(body, "source_type_groups"),
    }


def body_metadata(body: dict[str, Any]) -> dict[str, Any]:
    metadata = body.get("metadata")
    return metadata if isinstance(metadata, dict) else {}


def body_value(body: dict[str, Any], *keys: str) -> Any:
    metadata = body_metadata(body)
    for key in keys:
        value = body.get(key)
        if value is not None:
            return value
        value = metadata.get(key)
        if value is not None:
            return value
    return None


def conversation_id_from_body(body: dict[str, Any]) -> str | None:
    value = body_value(body, "conversation_id", "sana_conversation_id")
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def thread_id_from_body(body: dict[str, Any]) -> str | None:
    value = body_value(body, "prompt_cache_key", "thread_id", "threadId")
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def state_limit() -> int:
    raw = os.environ.get("SANA2API_MAX_STATE", "1000")
    try:
        return max(1, int(raw))
    except ValueError:
        return 1000


def prune_response_store() -> None:
    limit = state_limit()
    overflow = len(RESPONSE_STORE) - limit
    if overflow <= 0:
        return
    for response_id, stored in sorted(
        RESPONSE_STORE.items(),
        key=lambda item: item[1].created_at,
    )[:overflow]:
        RESPONSE_STORE.pop(response_id, None)
        for output_item_id, item_stored in list(OUTPUT_ITEM_STORE.items()):
            if item_stored is stored:
                OUTPUT_ITEM_STORE.pop(output_item_id, None)
        for thread_id, thread_stored in list(THREAD_STORE.items()):
            if thread_stored is stored:
                THREAD_STORE.pop(thread_id, None)
        for conversation_id, stored_response_id in list(CONVERSATION_STORE.items()):
            if stored_response_id == response_id:
                CONVERSATION_STORE.pop(conversation_id, None)


def store_response_state(
    *,
    response_id: str,
    chat_id: str,
    assistant_message_id: str | None,
    output_item_id: str | None,
    model: str,
    conversation_id: str | None,
    thread_id: str | None,
    created_at: int | None = None,
    output_item_ids: list[str] | None = None,
    tools_signature_value: str = "",
    tools_value: Any | None = None,
    latest_user_text: str | None = None,
) -> None:
    with RESPONSE_STORE_LOCK:
        item_ids = output_item_ids if output_item_ids is not None else ([output_item_id] if output_item_id else [])
        stored = StoredResponse(
            chat_id=chat_id,
            assistant_message_id=assistant_message_id,
            output_item_id=item_ids[0] if item_ids else None,
            model=model,
            created_at=created_at or int(time.time()),
            tools_signature=tools_signature_value,
            tools=clone_tools(tools_value) if clone_stored_tools_enabled() else tools_value,
            latest_user_text=latest_user_text,
        )
        RESPONSE_STORE[response_id] = stored
        for item_id in item_ids:
            if item_id:
                OUTPUT_ITEM_STORE[item_id] = stored
        if thread_id:
            THREAD_STORE[thread_id] = stored
        if conversation_id:
            CONVERSATION_STORE[conversation_id] = response_id
        prune_response_store()


def get_stored_response(response_id: Any) -> StoredResponse | None:
    if not response_id:
        return None
    with RESPONSE_STORE_LOCK:
        return RESPONSE_STORE.get(str(response_id))


def get_conversation_response(conversation_id: str | None) -> tuple[str | None, StoredResponse | None]:
    if not conversation_id:
        return None, None
    with RESPONSE_STORE_LOCK:
        response_id = CONVERSATION_STORE.get(conversation_id)
        stored = RESPONSE_STORE.get(response_id) if response_id else None
    return response_id, stored


def get_stored_response_from_input(input_value: Any) -> StoredResponse | None:
    with RESPONSE_STORE_LOCK:
        for item_id in find_output_item_ids(input_value):
            stored = OUTPUT_ITEM_STORE.get(item_id)
            if stored:
                return stored
    return None


def get_thread_response(thread_id: str | None) -> StoredResponse | None:
    if not thread_id:
        return None
    with RESPONSE_STORE_LOCK:
        return THREAD_STORE.get(thread_id)


def response_context(body: dict[str, Any], model: str) -> ResponseContext:
    chat_id = body_value(body, "sana_chat_id", "chat_id")
    parent_message_id = body_value(body, "sana_parent_message_id", "parent_message_id")
    previous_response_id = body_value(body, "previous_response_id")
    conversation_id = conversation_id_from_body(body)
    thread_id = thread_id_from_body(body)
    is_continuation = bool(parent_message_id)
    previous_tools_signature: str | None = None
    previous_tools: Any | None = None
    previous_latest_user_text: str | None = None

    stored = get_stored_response(previous_response_id)
    if not stored and conversation_id:
        previous_response_id, stored = get_conversation_response(conversation_id)
    if not stored:
        stored = get_stored_response_from_input(body.get("input"))
    if not stored:
        stored = get_thread_response(thread_id)

    if stored:
        if not chat_id:
            chat_id = stored.chat_id
        if not parent_message_id:
            parent_message_id = stored.assistant_message_id
        model = model or stored.model
        is_continuation = True
        previous_tools_signature = stored.tools_signature
        previous_tools = stored.tools
        previous_latest_user_text = stored.latest_user_text

    return ResponseContext(
        chat_id=str(chat_id or nanoid()),
        parent_message_id=str(parent_message_id) if parent_message_id else None,
        previous_response_id=str(previous_response_id) if previous_response_id else None,
        conversation_id=conversation_id,
        thread_id=thread_id,
        model=model,
        is_continuation=is_continuation,
        previous_tools_signature=previous_tools_signature,
        previous_tools=previous_tools,
        previous_latest_user_text=previous_latest_user_text,
    )


def make_response_object(
    *,
    response_id: str,
    message_id: str,
    model: str,
    text: str,
    output_items: list[dict[str, Any]] | None = None,
    status: str = "completed",
    finish_reason: str | None = None,
    previous_response_id: str | None = None,
    created_at: int | None = None,
) -> dict[str, Any]:
    created = created_at or int(time.time())
    output = output_items if output_items is not None else [message_output_item(message_id, text, status)]
    output_text = output_text_from_items(output)
    token_basis = output_text or text
    input_tokens = max(1, len(token_basis) // 6) if token_basis else 0
    output_tokens = max(1, len(token_basis) // 4) if token_basis else 0
    return {
        "id": response_id,
        "object": "response",
        "created_at": created,
        "status": status,
        "error": None,
        "incomplete_details": None,
        "instructions": None,
        "max_output_tokens": None,
        "model": model,
        "output": output,
        "output_text": output_text,
        "parallel_tool_calls": False,
        "previous_response_id": previous_response_id,
        "reasoning": {"effort": None, "summary": None},
        "store": True,
        "temperature": None,
        "text": {"format": {"type": "text"}},
        "tool_choice": "auto",
        "tools": [],
        "top_p": None,
        "truncation": "disabled",
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
        "finish_reason": finish_reason,
    }


def response_created_event(response_id: str, model: str, created_at: int) -> dict[str, Any]:
    return {
        "type": "response.created",
        "response": {
            "id": response_id,
            "object": "response",
            "created_at": created_at,
            "status": "in_progress",
            "model": model,
            "output": [],
        },
    }


def response_in_progress_event(response_id: str, model: str, created_at: int) -> dict[str, Any]:
    return {
        "type": "response.in_progress",
        "response": {
            "id": response_id,
            "object": "response",
            "created_at": created_at,
            "status": "in_progress",
            "model": model,
            "output": [],
        },
    }
