---
name: mario-chat-to-note
description: 把 T3 Code / Claude Code / Codex 的高质量对话整理成结构化知识笔记。按宿主路由读取完整对话记录（T3 用 t3_thread_read，原生 CLI 用脚本按可核验会话 ID 或显式路径解析 transcript，抗 compaction 不靠回忆），去噪提炼结论、推理链、决策依据与代码方案，支持凭据脱敏、自定义导出路径与底部安全折叠原文。当用户要求整理、沉淀或导出对话笔记时使用。
---

# Chat to Note

把 T3 Code / Claude Code / Codex 的高质量对话整理成可复用的结构化笔记，保留结论、推理链、决策依据与关键代码，去除寒暄、试错与工具过程噪声。

## 1. 核心机制：按宿主取真相，绝不靠回忆

Compaction 后模型只剩摘要，原始细节会丢失。整理前必须按当前宿主获取完整原始对话（详细解析规范见 `references/transcript-parsing.md`）：

| 当前宿主 | 获取方式 | 注意事项 |
| --- | --- | --- |
| **T3 Code**（跨模型/多 Provider 线程） | 用 `t3_thread_read`（`view="messages"`）分页拉取当前或指定线程消息 | 严禁只读单一 CLI 的 `.jsonl`（会丢跨模型切换轮次且违反宿主规则） |
| **原生 Claude Code / Codex CLI** | 运行 `python3 <skill>/scripts/extract_transcript.py`（`<skill>` 为本 Skill 目录） | 仅凭可核验会话 ID 或 `--path` / `--session-id` 定位；身份不明立即停止，绝不按 `mtime` 盲猜 |
| **其他无来源宿主** | 停止并要求用户提供可核验 transcript 或导出文本 | 严禁仅凭会话记忆编造整理 |

## 2. 整理与安全原则

### 对话类型与结构（详细模板见 `references/templates.md`）

按主导内容定唯一主类型（混合对话可按主题分节，但全文只定 1 个 `conversation_type`）：

| 对话类型 | 强信号 | 推荐结构 |
| --- | --- | --- |
| 技术决策 | 「要不要用 X」「方案 A vs B」、取舍多 | 背景 → 方案 → 取舍 → 结论 |
| 知识问答 | 概念解释、「X 是什么」「为什么」 | Q&A 精炼（保留问答感） |
| 调试排错 | 报错、定位、排查尝试 | 问题 → 原因 → 解法 |
| 头脑风暴 | 发散想法、「还有没有别的思路」 | 想法清单 + 决策 |
| 代码实现 | 写代码、重构、实现需求 | 需求 → 要点 → 代码 |

### 删什么 / 留什么

- **删除**：寒暄确认、格式拉扯、无价值的失败试探、Read/Bash/Edit 工具过程噪声、运行时注入的系统包装块。
- **保留**：最终结论与决策、推理链、方案取舍依据、可直接复用的代码/配置/命令、反常识踩坑洞察、3–8 条有分量的原话（用 `> [!quote]` 标出），以及**仅存在于工具输出中但支撑结论的关键数字/测试/产物证据**。
- **按价值点重组**：将散落多轮的同类讨论合并到同一主题，不按时间流水账堆砌。

### 隐私与密钥红线

- 导出前必须排查 API Key、Bearer Token、私钥、账号密码等敏感凭据；若脚本报告 `SECRET_WARNINGS`，必须重跑 `--redact-secrets` 或手工脱敏，严禁明文写入桌面或 Vault。

## 3. 工作流程

### Step 0：提取与清洗对话

- **T3 Code**：调用 `t3_thread_read` 分页获取完整消息（长线程按需设 `limit=100`）；清理运行时包装标签（`<t3_code_instructions>`、`<t3_context>`、`<assistant_citations>` 等）。
- **原生 Claude / Codex**：运行：
  ```bash
  python3 <skill>/scripts/extract_transcript.py
  ```
  必要时传 `--path <file>` 或 `--session-id <id>`（加 `--tool claude|codex` 消歧），**不要直接读原始 jsonl**。
- **超 200 轮长对话省 Token 流程**：先运行 `--index` 看目录索引定位关键轮次，再用 `--select 1,5,12-20 --callout`（涉及凭据加 `--redact-secrets`）直接生成已逐行转义的精简折叠原文块，避免把几百轮全量灌进上下文或手工漏 `> ` 前缀。

### Step 1：定型与建大纲

- 通读提取内容，判断核心主题与对话类型：高置信（≥70%）直接执行，低置信先用一句话确认。
- 按价值点建立内部大纲（不在输出里展示大纲）。

### Step 2：提炼正文与 Frontmatter

按 `references/templates.md` 撰写结构化正文（结论先加粗，再写推理链与依据；表格仅在 3+ 真并列项时使用）。Frontmatter 规范：

```yaml
---
title: <提炼短标题，≤20 字，不用 session-id>
created: <YYYY-MM-DD>
type: 笔记
status: draft
tags:
  - <2-3 个连字符标签>
source: <T3 Code 多模型会话 | Claude Code 会话 | Codex 会话>
conversation_type: <5 类之一>
summary: <50 字以内一句话核心结论，写结论而非过程描述>
---
```

### Step 3：确定写入路径

- **用户显式指定位置优先**（如「导出到桌面」直接写 `~/Desktop/<短标题>.md`）。
- 未指定路径时，读取 `<skill>/vault-path.local`（单行归档目录绝对路径，已 gitignore）；文件不存在则询问用户并写入复用，目录不存在则自动创建。

### Step 4：追加底部折叠原文

正文末尾用 `---` 分隔，追加 `> [!note]- 点击展开对话原文` 折叠块：
- 原生 CLI 可直接用脚本 `--callout` 输出，确保内部代码块、空行和引用不破坏折叠结构；
- **超 200 轮精简**：保留首条用户输入 + 各主题代表轮次 + 最终结论（控制在 100–150 轮内），并在折叠块顶部注明：`> 已精简（原 N 轮，保留 M 轮），完整原文见：<transcript 路径或 T3 线程 ID>`。

### Step 5：可选排版、清理与汇报

- 若本机装有中文排版工具（如 `pangu`/`zhlint`）可按需运行，但必须核查并还原被误转义的 `> \[!note]` / `> \[!quote]`。
- 清理 Step 0 产生的临时文件（若使用了 `--output` 则无需额外清理）。
- 简明汇报输出路径、来源与轮数、判断的对话类型与提炼要点，并附一句「如不合适可让我用 X/Y 型重整」。

## 4. 质量自检

- [ ] 通过 T3 `t3_thread_read` 或 `extract_transcript.py` 获取真实对话，未靠回忆或直读 jsonl
- [ ] 结构匹配对话类型且按价值点重组，无寒暄/试错/工具过程噪声
- [ ] 保留结论、推理链、取舍依据、关键代码与 3–8 条 `> [!quote]` 金句
- [ ] 已核查无明文 API Key / Token / 私钥泄露
- [ ] 遵守用户指定导出路径（未指定才落盘 `vault-path.local`），底部折叠原文格式完整（超 200 轮已精简并标注来源）
- [ ] Frontmatter 完整（短标题、`source`、结论式 `summary`、2–3 个连字符 tag），临时文件已清理
