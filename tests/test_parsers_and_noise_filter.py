"""Unit tests for all v0.1 stateless parsers, auto-detection, and CLI noise filter."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from alder.models import SourceTool
from alder.parsers import (
    detect_file_source,
    parse_directory,
    parse_file,
    parse_markdown_paste,
    parse_text,
)
from alder.parsers.noise_filter import filter_turn_text

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class TestParsersAndNoiseFilter(unittest.TestCase):
    def test_chatgpt_dag_lineage_and_cjk(self) -> None:
        convs = parse_file(FIXTURES / "chatgpt_conversations.json")
        self.assertEqual(len(convs), 1)
        conv = convs[0]
        self.assertEqual(conv.source_tool, SourceTool.CHATGPT)
        self.assertEqual(conv.title, "Raft vs Paxos & Pre-Vote")
        self.assertEqual(len(conv.turns), 4)
        # Abandoned branch must not be included
        self.assertFalse(any("Old regenerated branch" in t.text for t in conv.turns))
        # Tool output must be stripped
        self.assertEqual(conv.noise_report.tool_blocks_stripped, 1)
        # Anchor extracted
        self.assertEqual(len(conv.anchors), 1)
        self.assertEqual(conv.anchors[0].tree_id, "tree_consensus")
        self.assertEqual(conv.anchors[0].node_id, "raft_core")
        # CJK conclusion preserved
        self.assertIn("Pre-Vote 阶段不递增 term", conv.turns[-1].text)
        self.assertEqual(conv.metadata["branch_points"], 1)

    def test_claude_export_strips_thinking_and_tools(self) -> None:
        convs = parse_file(FIXTURES / "claude_conversations.json")
        self.assertEqual(len(convs), 1)
        conv = convs[0]
        self.assertEqual(conv.source_tool, SourceTool.CLAUDE)
        self.assertEqual(len(conv.turns), 2)
        self.assertEqual(conv.noise_report.tool_blocks_stripped, 2)
        self.assertEqual(conv.noise_report.thinking_blocks_stripped, 1)
        self.assertEqual(conv.turns[0].metadata.get("files"), ["schema.sql"])
        self.assertIn("Never read live Cursor state.vscdb", conv.turns[1].text)
        self.assertEqual(conv.anchors[0].node_id, "sqlite_wal")

    def test_claude_code_jsonl_noise_reduction(self) -> None:
        convs = parse_file(FIXTURES / "claude_code_session.jsonl")
        self.assertEqual(len(convs), 1)
        conv = convs[0]
        self.assertEqual(conv.source_tool, SourceTool.CLAUDE_CODE)
        # Mechanical ack ("Let me check the schema file."), progress, thinking, and tool_use/tool_result all dropped!
        self.assertEqual(len(conv.turns), 2)
        self.assertEqual(conv.turns[0].role, "user")
        self.assertEqual(conv.turns[1].role, "assistant")
        self.assertIn("tokenize='trigram'", conv.turns[1].text)
        self.assertGreaterEqual(conv.noise_report.tool_blocks_stripped, 4)
        self.assertGreater(conv.noise_report.char_reduction_ratio, 0.70)
        self.assertEqual(conv.metadata["git_branch"], "feat/fts5")

    def test_codex_rollout_jsonl(self) -> None:
        convs = parse_file(FIXTURES / "codex_rollout.jsonl")
        self.assertEqual(len(convs), 1)
        conv = convs[0]
        self.assertEqual(conv.source_tool, SourceTool.CODEX)
        self.assertEqual(conv.id, "codex_sess_01")
        self.assertEqual(len(conv.turns), 2)
        self.assertEqual(conv.noise_report.tool_blocks_stripped, 2)
        self.assertEqual(conv.noise_report.thinking_blocks_stripped, 1)
        self.assertEqual(conv.turns[1].model, "o3-mini")
        self.assertEqual(conv.anchors[0].node_id, "json_canvas")

    def test_cursor_jsonl_and_vscdb_guardrail(self) -> None:
        convs = parse_file(FIXTURES / "cursor_transcript.jsonl")
        self.assertEqual(len(convs), 1)
        conv = convs[0]
        self.assertEqual(conv.source_tool, SourceTool.CURSOR)
        # "I will search the license notes." dropped as mechanical ack; decision turn kept
        self.assertEqual(len(conv.turns), 2)
        self.assertEqual(conv.noise_report.tool_blocks_stripped, 1)
        self.assertIsNotNone(conv.turns[0].timestamp)
        self.assertIn("EPL-2.0", conv.turns[1].text)

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "state.vscdb"
            bad.write_bytes(b"SQLite format 3\x00")
            with self.assertRaises(ValueError) as ctx:
                parse_file(bad)
            self.assertIn("prohibited in Alder v0.1", str(ctx.exception))

    def test_perplexity_markdown_paste_and_citations(self) -> None:
        convs = parse_file(FIXTURES / "perplexity_paste.md")
        self.assertEqual(len(convs), 1)
        conv = convs[0]
        self.assertEqual(conv.source_tool, SourceTool.PERPLEXITY)
        self.assertEqual(conv.title, "Apple FoundationModels Context Budgeting")
        self.assertEqual(len(conv.turns), 2)
        self.assertEqual(len(conv.turns[1].citations), 2)
        self.assertEqual(conv.anchors[0].node_id, "apple_fm")

    def test_cjk_markdown_paste_speakers(self) -> None:
        md = "用户：什么是 OKF？\n助手：结论：OKF 是开放知识格式，使用带 type 字段的 YAML frontmatter。"
        conv = parse_markdown_paste(md)
        self.assertEqual(conv.source_tool, SourceTool.MARKDOWN)
        self.assertEqual(len(conv.turns), 2)
        self.assertEqual(conv.turns[0].role, "user")
        self.assertEqual(conv.turns[1].role, "assistant")

    def test_noise_filter_strips_ansi_wrappers_and_large_diffs(self) -> None:
        noisy = (
            "\x1b[32mPASS\x1b[0m\n"
            "<system-reminder>hidden prompt</system-reminder>\n"
            "```diff\n" + ("+added line\n" * 60) + "```\n"
            "Decision: keep one-way export to avoid merge conflicts."
        )
        cleaned, tags = filter_turn_text(noisy, role="assistant")
        self.assertNotIn("\x1b[", cleaned)
        self.assertNotIn("hidden prompt", cleaned)
        self.assertIn("[diff omitted by noise filter]", cleaned)
        self.assertIn("Decision: keep one-way export", cleaned)
        self.assertIn("ansi_stripped", tags)
        self.assertIn("system_wrapper_stripped", tags)
        self.assertIn("large_diff_collapsed", tags)

    def test_parse_directory_auto_detects_all_fixtures(self) -> None:
        convs = parse_directory(FIXTURES)
        tools = {c.source_tool for c in convs}
        self.assertEqual(
            tools,
            {
                SourceTool.CHATGPT,
                SourceTool.CLAUDE,
                SourceTool.CLAUDE_CODE,
                SourceTool.CODEX,
                SourceTool.CURSOR,
                SourceTool.ANTIGRAVITY,
                SourceTool.PERPLEXITY,
            },
        )
        self.assertEqual(detect_file_source(FIXTURES / "codex_rollout.jsonl"), SourceTool.CODEX)

    def test_parse_text_handles_single_object_claude_and_enforces_vscdb_guard(self) -> None:
        single_claude = (
            '{"uuid":"c_single","name":"Single Claude JSON","chat_messages":'
            '[{"uuid":"m1","sender":"human","text":"Why FTS5?"},'
            '{"uuid":"m2","sender":"assistant","text":"Decision: FTS5 is zero-dependency."}]}'
        )
        convs = parse_text(single_claude)
        self.assertEqual(len(convs), 1)
        self.assertEqual(convs[0].source_tool, SourceTool.CLAUDE)
        self.assertEqual(len(convs[0].turns), 2)

        # Unconditionally blocks state.vscdb even when explicit source="cursor" is supplied
        for bad_name in ("/Users/me/globalStorage/state.vscdb", "workspace.sqlite3", "cache.db"):
            with self.assertRaises(ValueError):
                parse_text("{}", filename=bad_name, source="cursor")


if __name__ == "__main__":
    unittest.main()
