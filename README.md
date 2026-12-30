# Chat to Note · 对话转结构化笔记 Skill

> 把 **T3 Code / Claude Code / Codex** 的高质量对话整理成结构化知识笔记——按宿主读取完整对话抗 compaction、按对话类型选结构、去试错过程、留决策链与推理、凭据脱敏防泄露、底部安全折叠原文。

## ✨ 特性

- 🧠 **按宿主取真相，不靠回忆**：T3 Code 多模型线程走 `t3_thread_read`；原生 Claude Code / Codex CLI 走 `extract_transcript.py` 按可核验会话 ID 或显式路径解析 `.jsonl`（绝不按 `mtime` 盲猜）
- 🧹 **深度去噪与超长会话省 Token**：自动过滤 `thinking`、`tool_use`、Codex 系统注入块与 T3 运行时包装块；超 200 轮支持 `--index` 先看目录再用 `--select` 精准抽样
- 🔒 **凭据防泄露**：自动扫描高置信 API Key / Token / 私钥并在 `stderr` 告警（永不回显明文），支持 `--redact-secrets` 一键脱敏
- 📎 **安全折叠原文**：内置 `--callout` 逐行生成合法 Obsidian 折叠块，内部代码块、空行和引用不破坏折叠结构
- 🧩 **按对话类型选结构**：自动判断技术决策 / 知识问答 / 调试排错 / 头脑风暴 / 代码实现五型，并支持导出到 Obsidian vault 或任意指定目录（如桌面）

## 📦 安装

手动安装过旧版的用户可先在原安装目录更新，再把目录名从 `chat-to-note` 改为 `mario-chat-to-note`。Codex 里用 `$mario-chat-to-note` 调用。

**Claude Code：**
```bash
git clone https://github.com/pamler1004/chat-to-note.git ~/.claude/skills/mario-chat-to-note
```

**Codex：**
```bash
git clone https://github.com/pamler1004/chat-to-note.git ~/.codex/skills/mario-chat-to-note
```

纯文本 skill，依赖 Python 3（仅用于 transcript 解析脚本，标准库无第三方依赖）。clone 完在对话里说「整理这次对话」「把会话存成笔记」「导出到桌面」即可触发。

## 🎯 用法

在 T3 Code、Claude Code 或 Codex 里结束一次高质量对话后，说「整理这次对话」（或指定位置如「导出到桌面」）。它会：

1. 按宿主提取完整对话（T3 用 `t3_thread_read`，原生 CLI 用 `extract_transcript.py`）
2. 清洗过程噪声与系统注入块，检查疑似敏感凭据
3. 判断对话类型，按匹配结构与价值点提炼：结论、推理链、决策依据、代码方案与金句
4. 底部追加合法折叠原文（超 200 轮自动用 `--index` + `--select` 精简并标注来源）
5. 写入指定目录，或默认归档到 Obsidian vault（由同目录 `vault-path.local` 配置，首次询问并记住）

### 常用脚本参数（原生 CLI）

```bash
# 查看超长对话目录索引
python3 scripts/extract_transcript.py --path <transcript.jsonl> --index

# 抽取指定轮次，自动脱敏并生成 Obsidian 折叠原文块
python3 scripts/extract_transcript.py --path <transcript.jsonl> --select 1,5,12-20 --callout --redact-secrets
```

### 对话类型自动判断

| 类型 | 结构 |
|---|---|
| 技术决策 | 背景 → 方案 → 取舍 → 结论 |
| 知识问答 | Q&A 精炼 |
| 调试排错 | 问题 → 原因 → 解法 |
| 头脑风暴 | 想法清单 + 决策 |
| 代码实现 | 需求 → 要点 → 代码 |

高置信（≥70%）直接生成，低置信才一句话请求确认。完成后附「如不合适可让我用 X/Y 型重整」。

## 🧪 测试

```bash
python3 -B -m unittest discover -s tests -v
```

## 🔗 同族 skill

- [zimu-to-note](https://github.com/pamler1004/zimu-to-note)：字幕/逐字稿 → 笔记（单向线性内容，去口播味，按主题重组）

## 📄 License

MIT
