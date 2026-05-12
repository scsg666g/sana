#!/usr/bin/env python3
"""HTTP and CLI layer for sana2api."""

from .core import *  # noqa: F401,F403


class OpenAIProxyHandler(BaseHTTPRequestHandler):
    server_version = "sana2api/0.1"
    protocol_version = "HTTP/1.1"

    def handle(self) -> None:
        try:
            super().handle()
        except CLIENT_DISCONNECT_EXCEPTIONS:
            debug_log("client disconnected before request completed")

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s - - [%s] %s\n" % (self.address_string(), self.log_date_time_string(), fmt % args))

    def _debug_incoming_request(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        debug_log(
            "incoming request",
            {
                "client": f"{self.client_address[0]}:{self.client_address[1]}",
                "method": self.command,
                "path": parsed.path,
                "query": parsed.query,
                "headers": headers_to_dict(self.headers),
            },
        )

    def do_OPTIONS(self) -> None:
        self._debug_incoming_request()
        self.send_response(204)
        self._send_common_headers()
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization,Content-Type,X-Sana-Cookie,X-Sana-Workspace-Id")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        try:
            self._debug_incoming_request()
            raw_path = urllib.parse.urlparse(self.path).path
            path = raw_path.rstrip("/") or "/"
            if path in {"/", "/health", "/v1/health"}:
                self._send_json(
                    {
                        "ok": True,
                        "service": "sana2api",
                        "pid": SERVER_PID,
                        "script": str(Path(__file__).resolve()),
                        "started_at": SERVER_STARTED_AT,
                        "started_at_iso": SERVER_STARTED_AT_ISO,
                        "code_version": SERVER_CODE_VERSION,
                    }
                )
            elif path in {"/v1/models", "/v1/mode"}:
                require_proxy_auth(self.headers)
                self.handle_models()
            elif path == "/v1/debug/tools":
                require_proxy_auth(self.headers)
                self.handle_debug_tools()
            elif path == "/v1/debug/selftest":
                require_proxy_auth(self.headers)
                self.handle_debug_selftest()
            else:
                require_proxy_auth(self.headers)
                raise ProxyError(404, f"Unknown endpoint: {path}", "not_found_error")
        except Exception as exc:
            self._handle_exception(exc)

    def do_POST(self) -> None:
        try:
            self._debug_incoming_request()
            require_proxy_auth(self.headers)
            path = urllib.parse.urlparse(self.path).path.rstrip("/")
            if path == "/v1/responses":
                body = self._read_json()
                if parse_bool(body.get("stream"), default=False):
                    self.handle_response_stream(body)
                else:
                    self.handle_response(body)
            else:
                raise ProxyError(404, f"Unknown endpoint: {path}", "not_found_error")
        except Exception as exc:
            self._handle_exception(exc)

    def handle_models(self) -> None:
        cookie = get_configured_cookie(self.headers)
        workspace_id = get_configured_workspace(self.headers)
        models: list[dict[str, Any]] = []

        if cookie and parse_bool(os.environ.get("SANA2API_FETCH_SANA_MODELS"), default=False):
            try:
                client = SanaClient(cookie=cookie, workspace_id=workspace_id)
                for model in client.list_models():
                    model_id = model.get("value") or model.get("modelName") or model.get("id")
                    if model_id:
                        models.append(
                            {
                                "id": str(model_id),
                                "object": "model",
                                "created": 0,
                                "owned_by": "sana",
                            }
                        )
            except ProxyError as exc:
                print(f"warning: failed to list Sana models, using configured fallback: {exc}", file=sys.stderr)
            except Exception as exc:
                print(f"warning: failed to list Sana models, using configured fallback: {exc}", file=sys.stderr)

        env_models = os.environ.get("SANA_MODELS")
        if env_models:
            for model_id in [item.strip() for item in env_models.split(",") if item.strip()]:
                if not any(model["id"] == model_id for model in models):
                    models.append({"id": model_id, "object": "model", "created": 0, "owned_by": "sana"})

        default_model = os.environ.get("SANA_MODEL") or "sana"
        if default_model and not any(model["id"] == default_model for model in models):
            models.append({"id": default_model, "object": "model", "created": 0, "owned_by": "sana"})

        model_ids = [str(model.get("id") or "") for model in models if model.get("id")]
        codex_catalog = codex_models_response_for_sana(model_ids)
        self._send_json({"object": "list", "data": models, **codex_catalog})

    def handle_debug_tools(self) -> None:
        diagnostics = current_tool_diagnostics()
        self._send_json(
            {
                "ok": True,
                "service": "sana2api",
                "pid": SERVER_PID,
                "code_version": SERVER_CODE_VERSION,
                "fallback_enabled": fallback_tool_call_enabled(),
                "project_analysis_fallback_enabled": project_analysis_fallback_enabled(),
                "agentic_task_fallback_enabled": agentic_task_fallback_enabled(),
                "continuation_protocol_mode": continuation_protocol_mode(),
                "tool_result_context_mode": tool_result_context_mode(),
                "sana_first_tool_decision_enabled": sana_first_tool_decision_enabled(),
                "sana_first_retry_mode": sana_first_retry_mode(),
                "codex_skills_enabled": codex_skills_enabled(),
                "codex_skills_dir": str(codex_skills_dir()),
                "codex_skill_count": len(load_codex_skills()),
                "last_tools": diagnostics,
            }
        )

    def handle_debug_selftest(self) -> None:
        result = codex_tool_protocol_selftest()
        self._send_json(result, status=200 if result.get("ok") else 500)

    def handle_response(self, body: dict[str, Any]) -> None:
        model = str(body.get("model") or os.environ.get("SANA_MODEL") or "")
        context = response_context(body, model)
        effective_body = body_with_effective_tools(body, context)
        tools = effective_body.get("tools")
        prompt = extract_prompt(
            effective_body,
            include_initial_context=not context.is_continuation,
            latest_user_only=context.is_continuation,
            previous_tools_signature=context.previous_tools_signature,
            previous_latest_user_text=context.previous_latest_user_text,
        )
        latest_user_text = latest_user_text_from_request(effective_body)
        effective_user_text = latest_user_text or context.previous_latest_user_text
        response_id = openai_id("resp")
        message_id = openai_id("msg")
        used_model = context.model or "sana"
        pre_sana_items = deterministic_pre_sana_output_items(tools, effective_body, effective_user_text)
        if pre_sana_items:
            output_item_ids = [str(item["id"]) for item in pre_sana_items if item.get("id")]
            store_response_state(
                response_id=response_id,
                chat_id=context.chat_id,
                assistant_message_id=None,
                output_item_id=message_id,
                output_item_ids=output_item_ids,
                model=used_model,
                conversation_id=context.conversation_id,
                thread_id=context.thread_id,
                tools_signature_value=tools_signature(tools),
                tools_value=tools,
                latest_user_text=effective_user_text,
            )
            response = make_response_object(
                response_id=response_id,
                message_id=message_id,
                model=used_model,
                text=output_text_from_items(pre_sana_items),
                output_items=pre_sana_items,
                finish_reason="stop",
                previous_response_id=context.previous_response_id,
            )
            debug_log("pre-sana deterministic response body", response)
            self._send_json(response)
            return
        client = SanaClient(
            cookie=get_configured_cookie(self.headers),
            workspace_id=get_configured_workspace(self.headers, body),
        )
        result, retried = send_sana_with_retry(
            client,
            context=context,
            body=effective_body,
            prompt=prompt,
        )
        debug_log(
            "debug summary",
            {
                "stream": False,
                "model": result.model or context.model or "sana",
                "chat_id": context.chat_id,
                "parent_message_id": context.parent_message_id,
                "thread_id": context.thread_id,
                "is_continuation": context.is_continuation,
                "included_initial_context": not context.is_continuation,
                "retried_after_tool_result": retried,
                "assistant_message_id": result.assistant_message_id,
                "finish_reason": result.finish_reason,
                "text": result.text,
            },
        )

        used_model = result.model or context.model or "sana"
        output_items = output_items_from_sana_result(result, tools, effective_body, effective_user_text)
        output_item_ids = [str(item["id"]) for item in output_items if item.get("id")]
        store_response_state(
            response_id=response_id,
            chat_id=context.chat_id,
            assistant_message_id=result.assistant_message_id,
            output_item_id=message_id,
            output_item_ids=output_item_ids,
            model=used_model,
            conversation_id=context.conversation_id,
            thread_id=context.thread_id,
            tools_signature_value=tools_signature(tools),
            tools_value=tools,
            latest_user_text=effective_user_text,
        )

        response = make_response_object(
            response_id=response_id,
            message_id=message_id,
            model=used_model,
            text=result.text,
            output_items=output_items,
            finish_reason=result.finish_reason,
            previous_response_id=context.previous_response_id,
        )
        debug_log("outbound response body", response)
        self._send_json(response)

    def handle_response_stream(self, body: dict[str, Any]) -> None:
        model = str(body.get("model") or os.environ.get("SANA_MODEL") or "")
        context = response_context(body, model)
        effective_body = body_with_effective_tools(body, context)
        tools = effective_body.get("tools")
        prompt = extract_prompt(
            effective_body,
            include_initial_context=not context.is_continuation,
            latest_user_only=context.is_continuation,
            previous_tools_signature=context.previous_tools_signature,
            previous_latest_user_text=context.previous_latest_user_text,
        )
        response_id = openai_id("resp")
        message_id = openai_id("msg")
        created_at = int(time.time())
        used_model = context.model or "sana"
        sequence_number = 0
        latest_user_text = latest_user_text_from_request(effective_body)
        effective_user_text = latest_user_text or context.previous_latest_user_text
        pre_sana_items = deterministic_pre_sana_output_items(tools, effective_body, effective_user_text)
        client: SanaClient | None = None
        if not pre_sana_items:
            client = SanaClient(
                cookie=get_configured_cookie(self.headers),
                workspace_id=get_configured_workspace(self.headers, body),
            )

        self.send_response(200)
        self._send_common_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        self._write_sse("response.created", response_created_event(response_id, used_model, created_at))
        self._write_sse("response.in_progress", response_in_progress_event(response_id, used_model, created_at))

        if pre_sana_items:
            self._finish_response_stream_items(
                context=context,
                body=effective_body,
                response_id=response_id,
                message_id=message_id,
                created_at=created_at,
                used_model=used_model,
                sequence_number=sequence_number,
                output_items=pre_sana_items,
                final_text=output_text_from_items(pre_sana_items),
                assistant_message_id=None,
                finish_reason="stop",
                effective_user_text=effective_user_text,
            )
            return

        if tools:
            self._finish_response_stream_buffered(
                client=client,
                context=context,
                body=effective_body,
                prompt=prompt,
                response_id=response_id,
                message_id=message_id,
                created_at=created_at,
                used_model=used_model,
                sequence_number=sequence_number,
            )
            return

        self._finish_response_stream_live(
            client=client,
            context=context,
            body=effective_body,
            prompt=prompt,
            response_id=response_id,
            message_id=message_id,
            created_at=created_at,
            used_model=used_model,
            sequence_number=sequence_number,
        )

    def _finish_response_stream_items(
        self,
        *,
        context: ResponseContext,
        body: dict[str, Any],
        response_id: str,
        message_id: str,
        created_at: int,
        used_model: str,
        sequence_number: int,
        output_items: list[dict[str, Any]],
        final_text: str,
        assistant_message_id: str | None,
        finish_reason: str | None,
        effective_user_text: str | None,
    ) -> None:
        for output_index, item in enumerate(output_items):
            if item.get("type") == "message":
                content_part = item["content"][0]
                in_progress_item = {
                    "id": item["id"],
                    "type": "message",
                    "status": "in_progress",
                    "role": "assistant",
                    "content": [],
                }
                self._write_sse(
                    "response.output_item.added",
                    {
                        "type": "response.output_item.added",
                        "response_id": response_id,
                        "output_index": output_index,
                        "item": in_progress_item,
                        "sequence_number": sequence_number,
                    },
                )
                sequence_number += 1
                self._write_sse(
                    "response.content_part.added",
                    {
                        "type": "response.content_part.added",
                        "response_id": response_id,
                        "item_id": item["id"],
                        "output_index": output_index,
                        "content_index": 0,
                        "part": {"type": "output_text", "text": "", "annotations": []},
                        "sequence_number": sequence_number,
                    },
                )
                sequence_number += 1
                text = str(content_part.get("text") or "")
                if text:
                    self._write_sse(
                        "response.output_text.delta",
                        {
                            "type": "response.output_text.delta",
                            "response_id": response_id,
                            "item_id": item["id"],
                            "output_index": output_index,
                            "content_index": 0,
                            "delta": text,
                            "sequence_number": sequence_number,
                        },
                    )
                    sequence_number += 1
                self._write_sse(
                    "response.output_text.done",
                    {
                        "type": "response.output_text.done",
                        "response_id": response_id,
                        "item_id": item["id"],
                        "output_index": output_index,
                        "content_index": 0,
                        "text": text,
                        "sequence_number": sequence_number,
                    },
                )
                sequence_number += 1
                self._write_sse(
                    "response.content_part.done",
                    {
                        "type": "response.content_part.done",
                        "response_id": response_id,
                        "item_id": item["id"],
                        "output_index": output_index,
                        "content_index": 0,
                        "part": content_part,
                        "sequence_number": sequence_number,
                    },
                )
                sequence_number += 1
            else:
                self._write_sse(
                    "response.output_item.added",
                    {
                        "type": "response.output_item.added",
                        "response_id": response_id,
                        "output_index": output_index,
                        "item": item,
                        "sequence_number": sequence_number,
                    },
                )
                sequence_number += 1
            self._write_sse(
                "response.output_item.done",
                {
                    "type": "response.output_item.done",
                    "response_id": response_id,
                    "output_index": output_index,
                    "item": item,
                    "sequence_number": sequence_number,
                },
            )
            sequence_number += 1

        final_response = make_response_object(
            response_id=response_id,
            message_id=message_id,
            model=used_model,
            text=final_text,
            output_items=output_items,
            finish_reason=finish_reason,
            previous_response_id=context.previous_response_id,
            created_at=created_at,
        )
        completed_event = {
            "type": "response.completed",
            "response": final_response,
            "sequence_number": sequence_number,
        }
        debug_log("outbound response.completed event", completed_event)
        self._write_sse("response.completed", completed_event)
        store_response_state(
            response_id=response_id,
            chat_id=context.chat_id,
            assistant_message_id=assistant_message_id,
            output_item_id=message_id,
            output_item_ids=[str(item["id"]) for item in output_items if item.get("id")],
            model=used_model,
            conversation_id=context.conversation_id,
            thread_id=context.thread_id,
            created_at=created_at,
            tools_signature_value=tools_signature(body.get("tools")),
            tools_value=body.get("tools"),
            latest_user_text=effective_user_text,
        )

    def _finish_response_stream_buffered(
        self,
        *,
        client: SanaClient,
        context: ResponseContext,
        body: dict[str, Any],
        prompt: str,
        response_id: str,
        message_id: str,
        created_at: int,
        used_model: str,
        sequence_number: int,
    ) -> None:
        progress_text = "Sana 正在分析需求并生成 Codex 工具调用，请稍等...\n"
        self._write_sse(
            "response.output_text.delta",
            {
                "type": "response.output_text.delta",
                "response_id": response_id,
                "item_id": message_id,
                "output_index": 0,
                "content_index": 0,
                "delta": progress_text,
                "sequence_number": sequence_number,
            },
        )
        sequence_number += 1
        try:
            result, retried = send_sana_with_retry(
                client,
                context=context,
                body=body,
                prompt=prompt,
            )
        except Exception as exc:
            self._finish_response_stream_error(
                context=context,
                response_id=response_id,
                message_id=message_id,
                created_at=created_at,
                used_model=used_model,
                sequence_number=sequence_number,
                exc=exc,
            )
            return

        used_model = result.model or used_model
        assistant_message_id = result.assistant_message_id
        finish_reason = result.finish_reason
        final_text = result.text
        debug_log(
            "debug summary",
            {
                "stream": True,
                "model": used_model,
                "chat_id": context.chat_id,
                "parent_message_id": context.parent_message_id,
                "thread_id": context.thread_id,
                "is_continuation": context.is_continuation,
                "included_initial_context": not context.is_continuation,
                "retried_after_tool_result": retried,
                "assistant_message_id": assistant_message_id,
                "finish_reason": finish_reason,
                "text": final_text,
            },
        )
        latest_user_text = latest_user_text_from_request(body)
        effective_user_text = latest_user_text or context.previous_latest_user_text
        tools = body.get("tools")
        output_items = output_items_from_sana_result(result, tools, body, effective_user_text)
        for output_index, item in enumerate(output_items):
            if item.get("type") == "message":
                content_part = item["content"][0]
                in_progress_item = {
                    "id": item["id"],
                    "type": "message",
                    "status": "in_progress",
                    "role": "assistant",
                    "content": [],
                }
                self._write_sse(
                    "response.output_item.added",
                    {
                        "type": "response.output_item.added",
                        "response_id": response_id,
                        "output_index": output_index,
                        "item": in_progress_item,
                        "sequence_number": sequence_number,
                    },
                )
                sequence_number += 1
                self._write_sse(
                    "response.content_part.added",
                    {
                        "type": "response.content_part.added",
                        "response_id": response_id,
                        "item_id": item["id"],
                        "output_index": output_index,
                        "content_index": 0,
                        "part": {"type": "output_text", "text": "", "annotations": []},
                        "sequence_number": sequence_number,
                    },
                )
                sequence_number += 1
                text = str(content_part.get("text") or "")
                if text:
                    self._write_sse(
                        "response.output_text.delta",
                        {
                            "type": "response.output_text.delta",
                            "response_id": response_id,
                            "item_id": item["id"],
                            "output_index": output_index,
                            "content_index": 0,
                            "delta": text,
                            "sequence_number": sequence_number,
                        },
                    )
                    sequence_number += 1
                self._write_sse(
                    "response.output_text.done",
                    {
                        "type": "response.output_text.done",
                        "response_id": response_id,
                        "item_id": item["id"],
                        "output_index": output_index,
                        "content_index": 0,
                        "text": text,
                        "sequence_number": sequence_number,
                    },
                )
                sequence_number += 1
                self._write_sse(
                    "response.content_part.done",
                    {
                        "type": "response.content_part.done",
                        "response_id": response_id,
                        "item_id": item["id"],
                        "output_index": output_index,
                        "content_index": 0,
                        "part": content_part,
                        "sequence_number": sequence_number,
                    },
                )
                sequence_number += 1
            else:
                self._write_sse(
                    "response.output_item.added",
                    {
                        "type": "response.output_item.added",
                        "response_id": response_id,
                        "output_index": output_index,
                        "item": item,
                        "sequence_number": sequence_number,
                    },
                )
                sequence_number += 1
            self._write_sse(
                "response.output_item.done",
                {
                    "type": "response.output_item.done",
                    "response_id": response_id,
                    "output_index": output_index,
                    "item": item,
                    "sequence_number": sequence_number,
                },
            )
            sequence_number += 1

        final_response = make_response_object(
            response_id=response_id,
            message_id=message_id,
            model=used_model,
            text=final_text,
            output_items=output_items,
            finish_reason=finish_reason,
            previous_response_id=context.previous_response_id,
            created_at=created_at,
        )
        completed_event = {
            "type": "response.completed",
            "response": final_response,
            "sequence_number": sequence_number,
        }
        debug_log("outbound response.completed event", completed_event)
        self._write_sse("response.completed", completed_event)
        store_response_state(
            response_id=response_id,
            chat_id=context.chat_id,
            assistant_message_id=assistant_message_id or message_id,
            output_item_id=message_id,
            output_item_ids=[str(item["id"]) for item in output_items if item.get("id")],
            model=used_model,
            conversation_id=context.conversation_id,
            thread_id=context.thread_id,
            created_at=created_at,
            tools_signature_value=tools_signature(tools),
            tools_value=tools,
            latest_user_text=effective_user_text,
        )

    def _finish_response_stream_live(
        self,
        *,
        client: SanaClient,
        context: ResponseContext,
        body: dict[str, Any],
        prompt: str,
        response_id: str,
        message_id: str,
        created_at: int,
        used_model: str,
        sequence_number: int,
    ) -> None:
        parts: list[str] = []
        assistant_message_id: str | None = None
        finish_reason: str | None = None
        output_started = False

        try:
            for event in client.send_message_events(**sana_request_kwargs(context=context, body=body, prompt=prompt)):
                event_type = event.get("type")
                if event_type == "start":
                    assistant_message_id = event.get("messageId") or assistant_message_id
                elif event_type == "text-delta":
                    delta = str(event.get("delta", ""))
                    if not delta:
                        continue
                    parts.append(delta)
                    if not output_started:
                        output_started = True
                        in_progress_item = {
                            "id": message_id,
                            "type": "message",
                            "status": "in_progress",
                            "role": "assistant",
                            "content": [],
                        }
                        self._write_sse(
                            "response.output_item.added",
                            {
                                "type": "response.output_item.added",
                                "response_id": response_id,
                                "output_index": 0,
                                "item": in_progress_item,
                                "sequence_number": sequence_number,
                            },
                        )
                        sequence_number += 1
                        self._write_sse(
                            "response.content_part.added",
                            {
                                "type": "response.content_part.added",
                                "response_id": response_id,
                                "item_id": message_id,
                                "output_index": 0,
                                "content_index": 0,
                                "part": {"type": "output_text", "text": "", "annotations": []},
                                "sequence_number": sequence_number,
                            },
                        )
                        sequence_number += 1
                    self._write_sse(
                        "response.output_text.delta",
                        {
                            "type": "response.output_text.delta",
                            "response_id": response_id,
                            "item_id": message_id,
                            "output_index": 0,
                            "content_index": 0,
                            "delta": delta,
                            "sequence_number": sequence_number,
                        },
                    )
                    sequence_number += 1
                elif event_type == "data-sana-event":
                    data = event.get("data") or {}
                    if isinstance(data, dict) and data.get("type") == "current-model":
                        payload = data.get("payload") or {}
                        if isinstance(payload, dict):
                            used_model = payload.get("modelId") or used_model
                elif event_type == "finish":
                    finish_reason = event.get("finishReason") or finish_reason
        except Exception as exc:
            self._finish_response_stream_error(
                context=context,
                response_id=response_id,
                message_id=openai_id("msg") if output_started else message_id,
                created_at=created_at,
                used_model=used_model,
                sequence_number=sequence_number,
                exc=exc,
            )
            return

        final_text = "".join(parts)
        output_item = message_output_item(message_id, final_text)
        if not output_started:
            self._write_sse(
                "response.output_item.added",
                {
                    "type": "response.output_item.added",
                    "response_id": response_id,
                    "output_index": 0,
                    "item": {
                        "id": message_id,
                        "type": "message",
                        "status": "in_progress",
                        "role": "assistant",
                        "content": [],
                    },
                    "sequence_number": sequence_number,
                },
            )
            sequence_number += 1
            self._write_sse(
                "response.content_part.added",
                {
                    "type": "response.content_part.added",
                    "response_id": response_id,
                    "item_id": message_id,
                    "output_index": 0,
                    "content_index": 0,
                    "part": {"type": "output_text", "text": "", "annotations": []},
                    "sequence_number": sequence_number,
                },
            )
            sequence_number += 1
        self._write_sse(
            "response.output_text.done",
            {
                "type": "response.output_text.done",
                "response_id": response_id,
                "item_id": message_id,
                "output_index": 0,
                "content_index": 0,
                "text": final_text,
                "sequence_number": sequence_number,
            },
        )
        sequence_number += 1
        self._write_sse(
            "response.content_part.done",
            {
                "type": "response.content_part.done",
                "response_id": response_id,
                "item_id": message_id,
                "output_index": 0,
                "content_index": 0,
                "part": output_item["content"][0],
                "sequence_number": sequence_number,
            },
        )
        sequence_number += 1
        self._write_sse(
            "response.output_item.done",
            {
                "type": "response.output_item.done",
                "response_id": response_id,
                "output_index": 0,
                "item": output_item,
                "sequence_number": sequence_number,
            },
        )
        sequence_number += 1

        debug_log(
            "debug summary",
            {
                "stream": True,
                "live": True,
                "model": used_model,
                "chat_id": context.chat_id,
                "parent_message_id": context.parent_message_id,
                "thread_id": context.thread_id,
                "is_continuation": context.is_continuation,
                "included_initial_context": not context.is_continuation,
                "retried_after_tool_result": False,
                "assistant_message_id": assistant_message_id,
                "finish_reason": finish_reason,
                "text": final_text,
            },
        )
        final_response = make_response_object(
            response_id=response_id,
            message_id=message_id,
            model=used_model,
            text=final_text,
            output_items=[output_item],
            finish_reason=finish_reason,
            previous_response_id=context.previous_response_id,
            created_at=created_at,
        )
        completed_event = {
            "type": "response.completed",
            "response": final_response,
            "sequence_number": sequence_number,
        }
        debug_log("outbound response.completed event", completed_event)
        self._write_sse("response.completed", completed_event)

        latest_user_text = latest_user_text_from_request(body)
        effective_user_text = latest_user_text or context.previous_latest_user_text
        tools = body.get("tools")
        store_response_state(
            response_id=response_id,
            chat_id=context.chat_id,
            assistant_message_id=assistant_message_id or message_id,
            output_item_id=message_id,
            output_item_ids=[message_id],
            model=used_model,
            conversation_id=context.conversation_id,
            thread_id=context.thread_id,
            created_at=created_at,
            tools_signature_value=tools_signature(tools),
            tools_value=tools,
            latest_user_text=effective_user_text,
        )

    def _finish_response_stream_error(
        self,
        *,
        context: ResponseContext,
        response_id: str,
        message_id: str,
        created_at: int,
        used_model: str,
        sequence_number: int,
        exc: Exception,
    ) -> None:
        error_type = getattr(exc, "error_type", "server_error")
        error_text = f"Sana request failed ({error_type}): {exc}"
        output_item = message_output_item(message_id, error_text)
        self._finish_response_stream_items(
            context=context,
            body={},
            response_id=response_id,
            message_id=message_id,
            created_at=created_at,
            used_model=used_model,
            sequence_number=sequence_number,
            output_items=[output_item],
            final_text=error_text,
            assistant_message_id=None,
            finish_reason="stop",
            effective_user_text=context.previous_latest_user_text,
        )

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            debug_log("incoming request body", {"raw": "", "json": {}})
            return {}
        raw = self.rfile.read(length)
        raw_text = raw.decode("utf-8", errors="replace")
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            debug_log("incoming request body parse failed", {"raw": raw_text, "error": str(exc)})
            raise ProxyError(400, f"Invalid JSON body: {exc}", "invalid_request_error") from exc
        if not isinstance(data, dict):
            debug_log("incoming request body", {"raw": raw_text, "json": data})
            raise ProxyError(400, "JSON body must be an object", "invalid_request_error")
        debug_log("incoming request body", data)
        return data

    def _send_common_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("X-Content-Type-Options", "nosniff")

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self._send_common_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _write_sse(self, event: str, payload: dict[str, Any]) -> None:
        raw = (
            f"event: {event}\n"
            f"data: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"
        ).encode("utf-8")
        self.wfile.write(raw)
        self.wfile.flush()

    def _handle_exception(self, exc: Exception) -> None:
        if isinstance(exc, CLIENT_DISCONNECT_EXCEPTIONS):
            debug_log(
                "client disconnected",
                {
                    "exception_type": type(exc).__name__,
                    "message": str(exc),
                },
            )
            return
        debug_log(
            "proxy exception",
            {
                "exception_type": type(exc).__name__,
                "message": str(exc),
                "traceback": traceback.format_exc(),
            },
        )
        if isinstance(exc, ProxyError):
            status = exc.status
            message = exc.message
            error_type = exc.error_type
        else:
            status = 500
            message = str(exc)
            error_type = "server_error"
            traceback.print_exc()

        payload = {
            "error": {
                "message": message,
                "type": error_type,
                "param": None,
                "code": None,
            }
        }
        try:
            self._send_json(payload, status=status)
        except CLIENT_DISCONNECT_EXCEPTIONS:
            pass


def assert_port_available(host: str, port: int) -> None:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind((host, port))
    except OSError as exc:
        raise ProxyError(
            500,
            f"Cannot start sana2api on {host}:{port}; port is already in use. "
            "Stop the existing server.py process first.",
            "server_error",
        ) from exc
    finally:
        probe.close()


def startup_payload(host: str, port: int) -> dict[str, Any]:
    return {
        "service": "sana2api",
        "pid": SERVER_PID,
        "script": str(Path(__file__).resolve()),
        "host": host,
        "port": port,
        "started_at": SERVER_STARTED_AT,
        "started_at_iso": SERVER_STARTED_AT_ISO,
        "code_version": SERVER_CODE_VERSION,
    }


def run_server(host: str, port: int) -> None:
    assert_port_available(host, port)
    try:
        server = ThreadingHTTPServer((host, port), OpenAIProxyHandler)
    except OSError as exc:
        raise ProxyError(
            500,
            f"Cannot start sana2api on {host}:{port}; port is already in use. "
            "Stop the existing server.py process first.",
            "server_error",
        ) from exc
    payload = startup_payload(host, port)
    print(f"sana2api listening on http://{host}:{port} pid={SERVER_PID} code={SERVER_CODE_VERSION}")
    print("Endpoints: POST /v1/responses, GET /v1/models, GET /v1/mode, GET /v1/health, GET /v1/debug/tools, GET /v1/debug/selftest")
    debug_log("server startup", payload)
    if debug_enabled():
        print(
            "Debug mode is enabled "
            f"(redact={debug_redact_enabled()}, body_limit={debug_body_limit()}, "
            f"instructions_limit={debug_instructions_limit()}, "
            f"debug_file={debug_file_path() or '-'})",
            file=sys.stderr,
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="OpenAI-compatible proxy for Sana")
    parser.add_argument("--host", default=os.environ.get("SANA2API_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("SANA2API_PORT", "8000")))
    parser.add_argument("--debug", action="store_true", help="print request/response debug logs to stderr")
    parser.add_argument(
        "--debug-no-redact",
        action="store_true",
        help="do not redact Authorization, Cookie, API keys, or token-like fields in debug logs",
    )
    parser.add_argument("--debug-file", default=None, help="also append debug logs to this file")
    args = parser.parse_args(argv)
    if args.debug:
        os.environ["SANA2API_DEBUG"] = "true"
    if args.debug_no_redact:
        os.environ["SANA2API_DEBUG_REDACT"] = "false"
    if args.debug_file:
        os.environ["SANA2API_DEBUG_FILE"] = args.debug_file
    try:
        run_server(args.host, args.port)
    except ProxyError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
