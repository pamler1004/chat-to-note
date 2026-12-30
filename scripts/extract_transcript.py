#!/usr/bin/env python3
"""extract_transcript.py — 从 Claude Code / Codex 的 transcript jsonl 提取可读对话文本。

用法:
  python3 extract_transcript.py                            # 仅凭可核验会话 ID 定位；否则提示显式指定
  python3 extract_transcript.py --path <file>              # 指定 transcript 文件
  python3 extract_transcript.py --session-id <id>          # 按精确文件名或完整 Codex UUID 定位
  python3 extract_transcript.py --path <file> --index      # 超长会话先看目录索引（省 Token）
  python3 extract_transcript.py --path <file> --select 1,5,10-20 --callout  # 提取指定轮次并生成 Obsidian 折叠块
  python3 extract_transcript.py --path <file> --redact-secrets              # 自动脱敏明显密钥/Token

输出:
  stdout — 输出文件路径（默认临时文件；传 --output 时为目标路径）
  stderr — 元信息：TOOL / PATH / TURNS / SELECTED / SECRET_WARNINGS / PREVIEW；>200 轮时附 TRUNCATE_SUGGESTED
"""

import argparse
import glob
import json
import os
import re
import sys
import tempfile

# Codex 运行时注入 user role 的纯系统噪声前缀（整条过滤）。
# 注意：<image ...> 是用户贴图，属于真实输入，不在过滤列表。
_CODEX_SYS_PREFIXES = (
    "<recommended_plugins>",
    "<environment_context>",
    "<in-app-browser-context",
    "<skill>",
    "<subagent_notification>",
    "<turn_aborted>",
    "<heartbeat>",
    "<codex_delegation>",
)

# T3 Code / 多宿主运行时包装块（从 user 文本中剥离，保留真实用户输入）。
_WRAPPER_BLOCK_RES = (
    re.compile(r"<t3_code_instructions>.*?</t3_code_instructions>", re.S | re.I),
    re.compile(r"<t3_context\b[^>]*>.*?</t3_context>", re.S | re.I),
    re.compile(r"<assistant_citations>.*?</assistant_citations>", re.S | re.I),
    re.compile(r"<CONTEXT_SUMMARY>.*?</CONTEXT_SUMMARY>", re.S),
    re.compile(r"<SYSTEM_MESSAGE>.*?</SYSTEM_MESSAGE>", re.S),
    re.compile(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", re.S),
)
_USER_REQUEST_RE = re.compile(r"<user_request>(.*?)</user_request>", re.S | re.I)
_HANDOFF_PREFIX_RE = re.compile(r"^Context handoff\s*\([^)]*\):", re.I)
_HANDOFF_USER_MSG_RE = re.compile(r"\nUser message:\s*\n(.*)\Z", re.S)

# 高置信明显凭据/密钥模式（用于告警与可选脱敏，避免把敏感凭据原样导出到笔记）。
_SECRET_PATTERNS = (
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("openai_key", re.compile(r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)")),
    ("bearer_token", re.compile(r"\bBearer\s+(?!<|\[|xxx|YOUR_|EXAMPLE)[A-Za-z0-9._~+/=-]{20,}\b")),
)


def detect_current_tool():
    """通过环境变量判断当前运行时（仅识别运行时，不表示已定位当前会话）。"""
    if os.environ.get("CLAUDECODE") == "1" or os.environ.get("CLAUDE_CODE_SESSION_ID"):
        return "claude"
    if any(k.startswith("CODEX") for k in os.environ):
        return "codex"
    return None


def find_current_session():
    """只用可核验的会话 ID 精确定位；运行时存在不代表当前会话身份。"""
    tool = detect_current_tool()
    if tool == "claude":
        sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
        if sid:
            files = glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))
            files = [p for p in files if os.path.basename(p).removesuffix(".jsonl") == sid]
            if len(files) == 1:
                return files[0], "claude"
            if len(files) > 1:
                return None
    elif tool == "codex":
        ids = [os.environ.get(k) for k in ("CODEX_SESSION_ID", "CODEX_ROLLOUT_ID")]
        codex_files = (
            glob.glob(os.path.expanduser("~/.codex/sessions/**/*.jsonl"), recursive=True)
            + glob.glob(os.path.expanduser("~/.codex/archived_sessions/*.jsonl"))
        )
        for sid in filter(None, ids):
            matches = [p for p in codex_files if session_id_matches(p, sid)]
            if len(matches) == 1:
                return matches[0], "codex"
            if len(matches) > 1:
                return None
    return None


def session_id_matches(path, session_id):
    """Match exact basename or a complete dated Codex rollout UUID suffix."""
    stem = os.path.basename(path).removesuffix(".jsonl")
    if stem == session_id:
        return True
    if not re.fullmatch(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        session_id,
    ):
        return False
    return re.fullmatch(
        rf"rollout-\d{{4}}-\d{{2}}-\d{{2}}(?:T\d{{2}}-\d{{2}}-\d{{2}})?-{re.escape(session_id)}",
        stem,
    ) is not None


def detect_tool(path):
    p = path.lower()
    if ".codex" in p or os.path.basename(p).startswith("rollout"):
        return "codex"
    return "claude"


def clean_message_text(role, text):
    """清理多宿主/T3 运行时包装块，保留真实对话正文。"""
    cleaned = text.strip()
    if not cleaned:
        return ""
    if role == "user":
        if cleaned.startswith(_CODEX_SYS_PREFIXES):
            return ""
        for pat in _WRAPPER_BLOCK_RES:
            cleaned = pat.sub("", cleaned)
        cleaned = cleaned.strip()
        m_req = _USER_REQUEST_RE.search(cleaned)
        if m_req:
            cleaned = m_req.group(1).strip()
        if _HANDOFF_PREFIX_RE.match(cleaned):
            m_tail = _HANDOFF_USER_MSG_RE.search(cleaned)
            cleaned = m_tail.group(1).strip() if m_tail else ""
        # 清理拆包后残留的空行堆栈
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def scan_secrets(turns):
    """扫描明显密钥/Token 形态，返回 [(turn_index, kind)]，绝不回显明文。"""
    findings = []
    for idx, (_, text) in enumerate(turns, 1):
        for kind, pat in _SECRET_PATTERNS:
            if pat.search(text):
                findings.append((idx, kind))
    return findings


def redact_secrets(turns):
    """将匹配到的高置信密钥/Token 替换为 [REDACTED:<kind>]。"""
    redacted = []
    for role, text in turns:
        new_text = text
        for kind, pat in _SECRET_PATTERNS:
            new_text = pat.sub(f"[REDACTED:{kind}]", new_text)
        redacted.append((role, new_text))
    return redacted


def parse_claude(path):
    """解析 Claude transcript jsonl -> [(role, text)]。

    过滤 isCompactSummary / isMeta / isSidechain；保留 user 文本 + assistant 的 text 块；
    丢弃 thinking / tool_use / tool_result。
    """
    turns = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            if d.get("type") not in ("user", "assistant"):
                continue
            if d.get("isCompactSummary") or d.get("isMeta") or d.get("isSidechain"):
                continue
            msg = d.get("message", {})
            role = msg.get("role", d["type"])
            content = msg.get("content")
            texts = []
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "text":
                        texts.append(block.get("text", ""))
            text = clean_message_text(role, "\n".join(t for t in texts if t and t.strip()))
            if text:
                turns.append((role, text))
    return turns


def parse_codex(path):
    """解析 Codex rollout jsonl -> [(role, text)]。

    取 response_item.payload.type=message 且 role in (user, assistant)；
    丢弃 developer / reasoning / custom_tool_call，并过滤系统注入的 user 噪声块。
    """
    turns = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            if d.get("type") != "response_item":
                continue
            p = d.get("payload", {})
            if p.get("type") != "message":
                continue
            role = p.get("role", "?")
            if role not in ("user", "assistant"):
                continue
            content = p.get("content", [])
            texts = []
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict):
                        texts.append(block.get("text", ""))
            text = clean_message_text(role, "\n".join(t for t in texts if t and t.strip()))
            if text:
                turns.append((role, text))
    return turns


def parse_select_spec(spec, total_turns):
    """解析 1-indexed 轮次筛选规格（如 '1,5,10-15'），返回去重递增索引列表。"""
    selected = set()
    for part in spec.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            bounds = token.split("-", 1)
            if not (bounds[0].isdigit() and bounds[1].isdigit()):
                raise ValueError(f"无效轮次区间: {token}")
            start, end = int(bounds[0]), int(bounds[1])
            if start < 1 or end < start:
                raise ValueError(f"无效轮次区间: {token}")
            for i in range(start, min(end, total_turns) + 1):
                selected.add(i)
        else:
            if not token.isdigit() or int(token) < 1:
                raise ValueError(f"无效轮次编号: {token}")
            idx = int(token)
            if idx <= total_turns:
                selected.add(idx)
    return sorted(selected)


def format_index(turns, source_path, tool):
    lines = [
        f"# 对话目录索引（{tool} transcript）",
        f"- 来源: `{source_path}`",
        f"- 总有效消息数: {len(turns)}",
        "",
    ]
    for i, (role, text) in enumerate(turns, 1):
        icon = "👤" if role == "user" else "🤖"
        preview = re.sub(r"\s+", " ", text).strip()[:90]
        lines.append(f"- #{i} {icon} {role} ({len(text)} 字): {preview}")
    return "\n".join(lines) + "\n"


def format_turns(numbered_turns, source_path, tool, total_turns=None, callout=False):
    is_trimmed = total_turns is not None and len(numbered_turns) < total_turns
    if callout:
        body_lines = []
        if is_trimmed:
            body_lines.append(
                f"> 已精简（原 {total_turns} 轮，保留 {len(numbered_turns)} 轮），完整原文见 transcript：`{source_path}`"
            )
            body_lines.append("")
        for orig_idx, (role, text) in numbered_turns:
            icon = "👤" if role == "user" else "🤖"
            body_lines.append(f"**{icon} {role} #{orig_idx}**")
            body_lines.append("")
            body_lines.extend(text.splitlines())
            body_lines.append("")
        quoted = ["> [!note]- 点击展开对话原文"]
        for ln in body_lines:
            quoted.append(f"> {ln}" if ln else ">")
        return "\n".join(quoted).rstrip() + "\n"

    lines = [
        f"# 对话原文（自动提取自 {tool} transcript）",
        f"- 来源: `{source_path}`",
        f"- 有效消息数: {len(numbered_turns)}" + (f" / 原 {total_turns}" if is_trimmed else ""),
        "",
    ]
    if is_trimmed:
        lines.append(
            f"> 已精简（原 {total_turns} 轮，保留 {len(numbered_turns)} 轮），完整原文见 transcript：`{source_path}`"
        )
        lines.append("")
    for orig_idx, (role, text) in numbered_turns:
        icon = "👤" if role == "user" else "🤖"
        lines.append(f"## {icon} {role} #{orig_idx}")
        lines.append("")
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="提取 Claude/Codex transcript 为可读对话文本")
    ap.add_argument("--path", help="指定 transcript 文件")
    ap.add_argument("--tool", choices=["claude", "codex"], help="强制工具类型")
    ap.add_argument("--session-id", help="按精确文件名或完整 Codex UUID 定位会话 ID")
    ap.add_argument("--index", action="store_true", help="仅输出轮次目录索引（用于超长对话先浏览再 --select）")
    ap.add_argument("--select", help="仅提取指定 1-indexed 轮次（如 1,5,12-20）")
    ap.add_argument("--callout", action="store_true", help="直接输出逐行转义的 Obsidian [!note] 折叠原文块")
    ap.add_argument("--redact-secrets", action="store_true", help="自动脱敏高置信 API Key / Token / 私钥")
    ap.add_argument("--output", help="写入指定文件路径（默认创建临时文件）")
    args = ap.parse_args(argv)

    if args.index and args.select:
        print("ERROR: --index 与 --select 不能同时使用", file=sys.stderr)
        sys.exit(2)

    if args.path:
        path = os.path.expanduser(args.path)
        tool = args.tool or detect_tool(path)
    elif args.session_id:
        tools = [args.tool] if args.tool else ["claude", "codex"]
        matches = []
        for candidate_tool in tools:
            if candidate_tool == "claude":
                files = glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))
                files = [p for p in files if os.path.basename(p).removesuffix(".jsonl") == args.session_id]
                matches.extend((p, candidate_tool) for p in files)
            else:
                files = (
                    glob.glob(os.path.expanduser("~/.codex/sessions/**/*.jsonl"), recursive=True)
                    + glob.glob(os.path.expanduser("~/.codex/archived_sessions/*.jsonl"))
                )
                matches.extend((p, candidate_tool) for p in files if session_id_matches(p, args.session_id))
        if len(matches) != 1:
            print(f"ERROR: 会话 ID 匹配 {len(matches)} 个文件；请用 --path 指定唯一 transcript", file=sys.stderr)
            sys.exit(2)
        path, tool = matches[0]
    else:
        cur = find_current_session()
        if cur and (not args.tool or cur[1] == args.tool):
            path, tool = cur
        else:
            print(
                "ERROR: 无法核验当前会话身份。请用 --path <transcript> 或 --session-id <id>；"
                "mtime 仅作候选，不能代表当前会话。",
                file=sys.stderr,
            )
            sys.exit(2)

    if not os.path.exists(path):
        print(f"ERROR: 文件不存在: {path}", file=sys.stderr)
        sys.exit(1)

    turns = parse_claude(path) if tool == "claude" else parse_codex(path)
    if not turns:
        print(f"ERROR: 未提取到任何对话内容: {path}", file=sys.stderr)
        sys.exit(1)

    secret_hits = scan_secrets(turns)
    if args.redact_secrets and secret_hits:
        turns = redact_secrets(turns)

    total_turns = len(turns)
    if args.index:
        out = format_index(turns, path, tool)
        selected_count = total_turns
    else:
        if args.select:
            try:
                indices = parse_select_spec(args.select, total_turns)
            except ValueError as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                sys.exit(2)
            if not indices:
                print("ERROR: --select 未命中任何有效轮次", file=sys.stderr)
                sys.exit(2)
            numbered = [(i, turns[i - 1]) for i in indices]
        else:
            numbered = list(enumerate(turns, 1))
        selected_count = len(numbered)
        out = format_turns(numbered, path, tool, total_turns=total_turns, callout=args.callout)

    if args.output:
        out_path = os.path.expanduser(args.output)
        parent = os.path.dirname(out_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(out)
    else:
        fd, out_path = tempfile.mkstemp(suffix=".md", prefix="transcript_")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(out)

    print(f"TOOL: {tool}", file=sys.stderr)
    print(f"PATH: {path}", file=sys.stderr)
    print(f"TURNS: {total_turns}", file=sys.stderr)
    if args.select:
        print(f"SELECTED: {selected_count}", file=sys.stderr)
    if total_turns > 200 and not args.select:
        print(
            f"TRUNCATE_SUGGESTED: {total_turns} 轮 > 200，建议先用 --index 浏览再用 --select 精简底部原文",
            file=sys.stderr,
        )
    if secret_hits:
        kinds = sorted({k for _, k in secret_hits})
        action = "已自动脱敏" if args.redact_secrets else "导出前请检查或加 --redact-secrets 脱敏"
        print(f"SECRET_WARNINGS: {len(secret_hits)} 处疑似凭据（{', '.join(kinds)}），{action}", file=sys.stderr)
    first_user = next((t for r, t in turns if r == "user"), "")
    safe_preview = redact_secrets([("user", first_user)])[0][1]
    print(f"PREVIEW: {safe_preview.replace(chr(10), ' ')[:80]}", file=sys.stderr)
    print(out_path)


if __name__ == "__main__":
    main()
