# sana2api

把 Sana 网页接口包装成 OpenAI 风格接口的小代理，当前支持：

- `POST /v1/responses`
- `GET /v1/models`
- `GET /v1/mode`，等同于 `/v1/models`

实现只使用 Python 标准库，不需要安装 FastAPI 或 Uvicorn。

## 启动

先复制配置文件：

```powershell
Copy-Item .\sana2api\.env.example .\sana2api\.env
```

编辑 `sana2api\.env`，至少填入：

```env
SANA_COOKIE=从浏览器复制的 Sana Cookie
SANA_WORKSPACE_ID=V4Tmyc6MTjbt
```

启动服务：

```powershell
python .\sana2api\server.py --host 127.0.0.1 --port 8000
```

## 首包加速

默认会用压缩模式构造首条发给 Sana 的上下文，保留自动化执行所需的工具协议、需求分析、逐步调用工具和验证要求，但不再把 Codex CLI 的长篇说明和完整工具 schema 原样展开。

可在 `.env` 中调整：

```env
SANA2API_INITIAL_CONTEXT_MODE=compact
SANA2API_TOOLS_DETAIL_MODE=compact
SANA2API_CONTINUATION_PROTOCOL_MODE=auto
SANA2API_TOOL_RESULT_CONTEXT_MODE=auto
SANA2API_SANA_FIRST_TOOL_DECISION=true
SANA2API_SANA_FIRST_RETRY_MODE=protocol_only
SANA2API_PROMPT_INSTRUCTIONS_LIMIT=1800
SANA2API_PROMPT_TOOL_DESCRIPTION_LIMIT=180
SANA2API_PROMPT_TOOL_ARGUMENTS_LIMIT=8
SANA2API_PROMPT_METADATA_LIMIT=1200
SANA2API_PROMPT_TOOL_OUTPUT_LIMIT=12000
SANA2API_PROMPT_TOOL_EXCHANGE_LIMIT=24000
SANA2API_STEPWISE_AGENTIC=auto
SANA2API_STEPWISE_AGENTIC_SCORE=3
SANA2API_STEPWISE_AGENTIC_TEXT_LIMIT=160
SANA2API_TOOL_CALL_EVENT_LIMIT=200
```

需要完全回到旧行为时设置：

```env
SANA2API_INITIAL_CONTEXT_MODE=full
SANA2API_TOOLS_DETAIL_MODE=full
SANA2API_STEPWISE_AGENTIC=off
```

`SANA2API_STEPWISE_AGENTIC=auto` 会对较复杂的自动化任务先返回本地侦察工具调用，再把压缩后的工具结果交给 Sana 继续下一小阶段，避免大需求一开始就让 Sana 一次性理解、规划和输出所有工具调用。

默认的 `SANA2API_SANA_FIRST_TOOL_DECISION=true` 表示由 Sana 自己判断是否需要返回 `<tool_call ...>`；代理只做工具协议说明、路径等事实拆分和格式转换。`SANA2API_SANA_FIRST_RETRY_MODE=protocol_only` 只在工具调用协议明显坏掉时重试；命令失败、文件不存在、编译错误、测试失败等真实工具结果会直接传回 Sana，让 Sana 下一轮继续判断。

工具输出会在发回 Sana 前智能压缩：优先保留错误、traceback、退出码、路径、写入/验证标记和输出头尾，长列表中间部分会省略。可用 `SANA2API_PROMPT_TOOL_OUTPUT_LIMIT` 控制单次工具输出预算，用 `SANA2API_PROMPT_TOOL_EXCHANGE_LIMIT` 控制一轮工具调用和结果的总预算。

针对 Codex CLI 兼容，代理会自动优先读取同级 `codex-main\.codex\skills`，也支持用 `SANA2API_CODEX_SKILLS_DIR` 指定路径。工具调用解析同时兼容 XML 标签、JSON 工具调用、Responses API `output` items，以及 `response.function_call_arguments.*` / `response.custom_tool_call_input.*` 分片事件；`SANA2API_TOOL_CALL_EVENT_LIMIT` 控制最多保留多少条疑似工具调用事件用于重组。

## 调试模式

临时开启：

```powershell
python .\sana2api\server.py --host 127.0.0.1 --port 8000 --debug
```

同时打印到控制台并保存到文件：

```powershell
python .\sana2api\server.py --host 127.0.0.1 --port 8000 --debug --debug-file .\sana2api\debug.log
```

或在 `.env` 中开启：

```env
SANA2API_DEBUG=true
SANA2API_DEBUG_REDACT=true
SANA2API_DEBUG_BODY_LIMIT=0
SANA2API_DEBUG_INSTRUCTIONS_LIMIT=50
SANA2API_DEBUG_FILE=.\sana2api\debug.log
```

调试日志会打印到服务端 stderr，包含：

- 入站请求：客户端地址、method、path、query、headers
- 入站请求体：Codex CLI 发来的完整 `/v1/responses` JSON body
- `debug summary`：便于排查 Sana 上下文的摘要，不是返回给客户端的响应体
- `outbound response body`：非流式 `/v1/responses` 真正返回给客户端的 JSON
- `outbound response.completed event`：流式 `/v1/responses` 最终返回给客户端的 `response.completed` SSE 事件

请求 body 里的 `instructions` 字段默认只保留前 50 字，其余省略；`tools` 字段只展示前两个工具并标出省略数量；其它字段保持原样。`SANA2API_DEBUG_BODY_LIMIT=0` 表示不做总长度截断。默认会打码 `Authorization`、`Cookie`、API key、token、secret 等字段。需要看完整原文时可以用：

```powershell
python .\sana2api\server.py --host 127.0.0.1 --port 8000 --debug --debug-no-redact
```

或设置：

```env
SANA2API_DEBUG_REDACT=false
```

本地工具协议自检：

```powershell
curl.exe http://127.0.0.1:8000/v1/debug/selftest
```

该端点不会请求 Sana，只检查代理是否仍能把 XML、JSON、Responses output items、函数参数分片和 custom tool 分片转换成 Codex CLI 可执行的工具调用。

## OpenAI SDK 用法

```python
from openai import OpenAI

client = OpenAI(
    api_key="not-needed-unless-you-set-SANA2API_API_KEY",
    base_url="http://127.0.0.1:8000/v1",
)

response = client.responses.create(
    model="sana",
    input="你好，介绍一下 Sana。",
)

print(response.output_text)
```

流式：

```python
with client.responses.stream(
    model="sana",
    input="写一段短诗",
) as stream:
    for text in stream.text_deltas:
        print(text, end="")
```

## 连续对话

代理会在内存里保存：

```text
response_id -> Sana chat_id + Sana parentMessageId
conversation_id -> 最新 response_id
```

下一轮不用重发完整历史，只需要发送新消息，并让代理找到上一轮 Sana 消息。

对于 Codex CLI 这类会把历史 `response.output` items 重放到下一轮 `input` 的客户端，代理会记录返回的 assistant output item id，并在下一轮请求的 `input` 中反查对应的 Sana `chat_id` 和 `parentMessageId`。这样即使客户端没有显式传 `previous_response_id`，也可以在同一进程内续上 Sana 会话。

Codex app-server 层的连续对话由 `threadId` 维护；到了模型 API 层，Codex core 会把该 thread 的历史转成完整 `input`，并通常带上稳定的 `prompt_cache_key`。代理会把 `prompt_cache_key` / `thread_id` / `threadId` 当作同一 CodexThread 的回退键：如果本轮 `input` 中找不到已记录的 output item id，就用这个线程键继续使用上一轮 Sana parent。

Codex CLI 每轮入站请求仍可能携带完整 `instructions`、`tools` 和 MCP 相关信息。如果代理没有找到已维护的 Sana 连续状态，会先把初始上下文包发给 Sana：`instructions` 原样作为指令，`tools` 会转换成工具调用协议说明和工具摘要。需要工具时模型应只输出 `<tool_call name="ToolName">{"arg":"value"}</tool_call>`，标签内 JSON 必须匹配工具输入 schema。`tool_choice`、`parallel_tool_calls`、`mcp`、`mcp_servers`、`tool_resources` 会作为上下文字段保留。随后代理附上 Codex 提供的完整历史，并从这轮开始维护映射；只要本轮已解析到 `parentMessageId`，续聊时才只转发最新 user 输入，且不再重复发送这些初始上下文。

方式一，使用 OpenAI Responses API 的 `previous_response_id`：

```python
r1 = client.responses.create(
    model="sana",
    input="我们来设计一个 API 网关。",
)

r2 = client.responses.create(
    model="sana",
    previous_response_id=r1.id,
    input="继续，加入鉴权设计。",
)
```

方式二，使用固定 `conversation_id`：

```python
r1 = client.responses.create(
    model="sana",
    input="我们来设计一个 API 网关。",
    metadata={"conversation_id": "project-api-gateway"},
)

r2 = client.responses.create(
    model="sana",
    input="继续，加入鉴权设计。",
    metadata={"conversation_id": "project-api-gateway"},
)
```

上下文优先级：

```text
显式 sana_chat_id / sana_parent_message_id
> previous_response_id
> metadata.conversation_id
> 新建 Sana 会话
```

注意：当前状态只保存在内存里，服务重启后连续对话状态会丢失。`SANA2API_MAX_STATE` 可以控制最多保存多少条 response 状态，默认 `1000`。

## curl 示例

```powershell
curl.exe http://127.0.0.1:8000/v1/models
```

```powershell
curl.exe http://127.0.0.1:8000/v1/responses `
  -H "Content-Type: application/json" `
  -d "{\"model\":\"sana\",\"input\":\"你好\"}"
```

流式：

```powershell
curl.exe -N http://127.0.0.1:8000/v1/responses `
  -H "Content-Type: application/json" `
  -d "{\"model\":\"sana\",\"input\":\"你好\",\"stream\":true}"
```

连续对话：

```powershell
curl.exe http://127.0.0.1:8000/v1/responses `
  -H "Content-Type: application/json" `
  -d "{\"model\":\"sana\",\"input\":\"第一轮\",\"metadata\":{\"conversation_id\":\"demo\"}}"

curl.exe http://127.0.0.1:8000/v1/responses `
  -H "Content-Type: application/json" `
  -d "{\"model\":\"sana\",\"input\":\"继续上一轮\",\"metadata\":{\"conversation_id\":\"demo\"}}"
```

如果设置了 `SANA2API_API_KEY`，请求需要加：

```text
Authorization: Bearer <SANA2API_API_KEY>
```

## 额外 Sana 参数

`/v1/responses` 除 OpenAI 常见字段外，还支持这些扩展字段：

- `sana_chat_id` 或 `chat_id`：指定 Sana 会话 id
- `sana_parent_message_id` 或 `parent_message_id`：指定父消息 id
- `previous_response_id`：使用上一次代理返回的 response id 继续上下文
- `conversation_id` 或 `sana_conversation_id`：固定会话 id，可放在 `metadata` 中
- `sana_web_search` 或 `web_search`：控制 Sana 搜索网页
- `sana_workspace_id`：覆盖默认 workspace
- `sana_intent` 或 `intent_type`：例如 `create-doc`、`create-image`
- `asset_ids`、`teamspace_ids`、`source_type_groups`

这些字段也可以放在 `metadata` 里传递。
