import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "extract_transcript.py"


class TranscriptParsingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = os.environ.copy()

    def tearDown(self):
        self.temp.cleanup()

    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_claude_filters_noise_and_t3_wrappers(self):
        transcript = self.root / "claude.jsonl"
        rows = [
            {"type": "user", "isCompactSummary": True, "message": {"role": "user", "content": "OLD SUMMARY"}},
            {"type": "user", "isMeta": True, "message": {"role": "user", "content": "META"}},
            {"type": "user", "isSidechain": True, "message": {"role": "user", "content": "SIDECHAIN"}},
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": (
                        "<t3_code_instructions>LONG RULES</t3_code_instructions>\n"
                        "<USER_REQUEST>\n帮我整理架构结论\n</USER_REQUEST>\n"
                        "<ADDITIONAL_METADATA>time</ADDITIONAL_METADATA>"
                    ),
                },
            },
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "thinking", "thinking": "INTERNAL THOUGHT"},
                        {"type": "tool_use", "name": "Read", "input": {"path": "a.py"}},
                        {"type": "text", "text": "核心结论：采用分层架构。"},
                    ],
                },
            },
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "content": "RAW FILE BYTES"}],
                },
            },
        ]
        transcript.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

        res = self.run_script("--path", str(transcript), "--tool", "claude")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("TURNS: 2", res.stderr)
        out = Path(res.stdout.strip()).read_text(encoding="utf-8")
        self.assertIn("帮我整理架构结论", out)
        self.assertIn("核心结论：采用分层架构。", out)
        for forbidden in ("OLD SUMMARY", "META", "SIDECHAIN", "LONG RULES", "INTERNAL THOUGHT", "RAW FILE BYTES"):
            self.assertNotIn(forbidden, out)

    def test_codex_filters_system_prefixes_and_keeps_image_and_handoff_user_msg(self):
        transcript = self.root / "rollout-2026-12-30T10-00-00-12345678-abcd-1234-abcd-1234567890ab.jsonl"
        rows = [
            {"type": "response_item", "payload": {"type": "message", "role": "developer", "content": [{"text": "DEV PROMPT"}]}},
            {"type": "response_item", "payload": {"type": "reasoning", "content": "SECRET REASONING"}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"text": "<recommended_plugins>foo</recommended_plugins>"}]}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"text": "<environment_context>cwd</environment_context>"}]}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"text": "<image src='a.png'> 帮我看看这张图"}]}},
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"text": "Context handoff (full_thread_summary):\nHuge history...\n\nUser message:\n真正的新问题"}],
                },
            },
            {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"text": "收到，分析如下。"}]}},
        ]
        transcript.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

        res = self.run_script("--path", str(transcript), "--tool", "codex")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("TURNS: 3", res.stderr)
        out = Path(res.stdout.strip()).read_text(encoding="utf-8")
        self.assertIn("<image src='a.png'> 帮我看看这张图", out)
        self.assertIn("真正的新问题", out)
        self.assertIn("收到，分析如下。", out)
        for forbidden in ("DEV PROMPT", "SECRET REASONING", "<recommended_plugins>", "Huge history"):
            self.assertNotIn(forbidden, out)

    def test_index_select_and_callout_formatting(self):
        transcript = self.root / "long.jsonl"
        rows = []
        for i in range(1, 206):
            role = "user" if i % 2 == 1 else "assistant"
            text = f"第 {i} 轮正文\n\n```python\nprint({i})\n```\n> 引用 {i}"
            rows.append({"type": role, "message": {"role": role, "content": text}})
        transcript.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

        idx_res = self.run_script("--path", str(transcript), "--tool", "claude", "--index")
        self.assertEqual(idx_res.returncode, 0, idx_res.stderr)
        self.assertIn("TRUNCATE_SUGGESTED:", idx_res.stderr)
        idx_out = Path(idx_res.stdout.strip()).read_text(encoding="utf-8")
        self.assertIn("#1 👤 user", idx_out)
        self.assertIn("#205 👤 user", idx_out)

        out_file = self.root / "callout.md"
        sel_res = self.run_script(
            "--path", str(transcript), "--tool", "claude",
            "--select", "1,100-101,205", "--callout", "--output", str(out_file),
        )
        self.assertEqual(sel_res.returncode, 0, sel_res.stderr)
        self.assertIn("SELECTED: 4", sel_res.stderr)
        self.assertNotIn("TRUNCATE_SUGGESTED:", sel_res.stderr)
        callout_lines = out_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(callout_lines[0], "> [!note]- 点击展开对话原文")
        self.assertTrue(all(line.startswith(">") for line in callout_lines))
        joined = "\n".join(callout_lines)
        self.assertIn("已精简（原 205 轮，保留 4 轮）", joined)
        self.assertIn("第 100 轮正文", joined)
        self.assertNotIn("第 50 轮正文", joined)

    def test_secret_warning_and_redaction(self):
        transcript = self.root / "secrets.jsonl"
        fake_key = "sk-proj-1234567890abcdefghijklmnop"
        fake_gh = "ghp_1234567890abcdefghijklmnop"
        rows = [
            {"type": "user", "message": {"role": "user", "content": f"key={fake_key} gh={fake_gh}"}},
            {"type": "assistant", "message": {"role": "assistant", "content": "不要明文保存密钥，使用 Bearer <token> 占位。"}},
        ]
        transcript.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

        warn_res = self.run_script("--path", str(transcript), "--tool", "claude")
        self.assertEqual(warn_res.returncode, 0, warn_res.stderr)
        self.assertIn("SECRET_WARNINGS:", warn_res.stderr)
        self.assertNotIn(fake_key, warn_res.stderr)

        redact_res = self.run_script("--path", str(transcript), "--tool", "claude", "--redact-secrets")
        self.assertEqual(redact_res.returncode, 0, redact_res.stderr)
        self.assertIn("已自动脱敏", redact_res.stderr)
        out = Path(redact_res.stdout.strip()).read_text(encoding="utf-8")
        self.assertNotIn(fake_key, out)
        self.assertNotIn(fake_gh, out)
        self.assertIn("[REDACTED:openai_key]", out)
        self.assertIn("[REDACTED:github_token]", out)
        self.assertIn("Bearer <token>", out)


if __name__ == "__main__":
    unittest.main()
