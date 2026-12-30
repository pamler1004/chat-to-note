# Transcript 解析与清洗规范

`scripts/extract_transcript.py` 的设计依据与维护参考，记录多宿主来源路由、Claude / Codex transcript 结构、T3 包装清理、长对话精简与凭据告警规则。

## 为什么用脚本而非模型直读

jsonl 动辄 1.7MB、结构嵌套深，模型直接读会爆 context 且易错。脚本做确定性清洗、索引、抽样、凭据告警与 Obsidian 折叠块格式化，把 LLM 上下文留给内容提炼。

> **T3 Code 多模型线程例外**：在 T3 Code 宿主内，单次会话常横跨 Claude Code / Codex / Antigravity 等多个 Provider，不应读单端 `.jsonl`，而应直接调用宿主提供的 `t3_thread_read`（`view="messages"`）分页拉取完整对话。

## Claude transcript

- **位置**：`~/.claude/projects/<工作目录转义>/<session-id>.jsonl`
- **解析规则**：
  1. 取 `type in (user, assistant)`，丢弃 `isCompactSummary` / `isMeta` / `isSidechain`；
  2. `content` 为 `str` 直接取；为 `list` 时只取 `block.type == "text"`，丢弃 `thinking` / `tool_use` / `tool_result`；
  3. 经 `clean_message_text` 剥离 T3/多宿主运行时包装块。

## Codex transcript

- **位置**：活跃 `~/.codex/sessions/YYYY/MM/rollout-*.jsonl` 与归档 `~/.codex/archived_sessions/rollout-*.jsonl`
- **解析规则**：
  1. 取 `type == "response_item"` 且 `payload.type == "message"` 且 `role in (user, assistant)`；丢弃 `developer` / `reasoning` / `custom_tool_call`；
  2. 过滤 8 类 Codex 运行时注入的纯系统 `user` 前缀（`<recommended_plugins>`、`<environment_context>`、`<in-app-browser-context`、`<skill>`、`<subagent_notification>`、`<turn_aborted>`、`<heartbeat>`、`<codex_delegation>`），保留 `<image ...>` 用户贴图；
  3. 经 `clean_message_text` 剥离 T3/多宿主运行时包装块。

## 多宿主与 T3 包装块清洗（`clean_message_text`）

对 Claude 与 Codex 的 `user` 消息统一清理以下运行时包装，只保留真实用户输入：
- 剥离 `<t3_code_instructions>`、`<t3_context>`、`<assistant_citations>`、`<CONTEXT_SUMMARY>`、`<SYSTEM_MESSAGE>`、`<ADDITIONAL_METADATA>`；
- 解包 `<USER_REQUEST>` / `<user_request>`；
- 若开头是 `Context handoff (...):` 历史摘要且末尾带 `User message:`，只提取真实 `User message:` 正文。

## 自动定位策略（Fail-Closed）

- 不传 `--path` / `--session-id` 时，仅当环境变量中的会话 ID 精确匹配唯一 transcript 才自动选中（Claude 匹配 `CLAUDE_CODE_SESSION_ID`，Codex 匹配 `CODEX_SESSION_ID` / `CODEX_ROLLOUT_ID` 对应完整文件名或完整 UUID 后缀）；
- 短 ID、部分 UUID、glob 元字符与多文件重名一律报错退出（码 2），绝不按 `mtime` 盲猜当前会话。

## 长对话精简、安全折叠与凭据扫描

- **`--index`**：仅输出每轮序号、角色、字数与前 90 字预览，便于超 200 轮对话先挑重点轮次；
- **`--select 1,5,12-20`**：按 1-indexed 编号/区间抽取代表轮次，并自动附注 `已精简（原 N 轮，保留 M 轮），完整原文见 transcript：...`；
- **`--callout`**：直接输出合法的 Obsidian `> [!note]- 点击展开对话原文` 块，逐行补齐 `> ` 前缀，防止内部空行、代码块或引用截断折叠结构；
- **凭据扫描与 `--redact-secrets`**：默认扫描高置信密钥/Token（OpenAI/Anthropic Key、GitHub Token、AWS Access Key、Private Key 块、非占位 Bearer Token），仅在 `stderr` 输出 `SECRET_WARNINGS`（绝不回显明文）；传入 `--redact-secrets` 自动替换为 `[REDACTED:<kind>]`；
- **`--output <path>`**：直接写入目标文件，替代创建 `/tmp/transcript_*.md`。

## 输出契约

- **stdout**：生成文件的绝对路径；
- **stderr**：`TOOL` / `PATH` / `TURNS`，按需附 `SELECTED`、`TRUNCATE_SUGGESTED`、`SECRET_WARNINGS` 与 `PREVIEW`。
