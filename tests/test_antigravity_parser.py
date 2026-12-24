"""Unit tests for the Antigravity `transcript.jsonl` parser."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from alder.models import SourceTool
from alder.parsers import detect_file_source, parse_antigravity_jsonl, parse_file

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class TestAntigravityParser(unittest.TestCase):
    def test_parses_en_cjk_strips_tool_noise_and_hydrates_truncated_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Mirror real Antigravity path layout: brain/<uuid>/.system_generated/logs/transcript.jsonl
            logs_dir = Path(tmp) / "brain" / "c13efc47-3c93-4c22-901e-4bd212ba03b2" / ".system_generated" / "logs"
            logs_dir.mkdir(parents=True)
            t_path = logs_dir / "transcript.jsonl"
            full_path = logs_dir / "transcript_full.jsonl"
            shutil.copy(FIXTURES / "antigravity_transcript.jsonl", t_path)
            shutil.copy(FIXTURES / "antigravity_transcript_full.jsonl", full_path)

            self.assertEqual(detect_file_source(t_path), SourceTool.ANTIGRAVITY)
            convs = parse_file(t_path)
            self.assertEqual(len(convs), 1)
            conv = convs[0]

            self.assertEqual(conv.source_tool, SourceTool.ANTIGRAVITY)
            self.assertEqual(conv.id, "c13efc47-3c93-4c22-901e-4bd212ba03b2")
            self.assertFalse(conv.metadata["is_subagent"])
            self.assertEqual(len(conv.turns), 4)

            # Metadata tags stripped from user turn
            self.assertNotIn("<ADDITIONAL_METADATA>", conv.turns[0].text)
            self.assertNotIn("<USER_SETTINGS_CHANGE>", conv.turns[0].text)
            self.assertEqual(conv.anchors[0].tree_id, "tree_alder")
            self.assertEqual(conv.anchors[0].node_id, "v01_shell")

            # Truncated visible turn 1 hydrated cleanly from transcript_full.jsonl
            self.assertIn("ALDER_SESSION_TOKEN", conv.turns[1].text)
            self.assertNotIn("<truncated>", conv.turns[1].text)

            # CJK turn preserved
            self.assertIn("tokenCount(for:)", conv.turns[3].text)

            # Tool outputs, tool-call-only planner turns, and system messages stripped
            self.assertGreaterEqual(conv.noise_report.tool_blocks_stripped, 4)
            self.assertGreaterEqual(conv.noise_report.thinking_blocks_stripped, 2)
            self.assertGreater(conv.noise_report.char_reduction_ratio, 0.55)

    def test_detects_subagent_transcript_without_user_request_tag(self) -> None:
        lines = [
            '{"step_index":0,"source":"USER_EXPLICIT","type":"USER_INPUT","status":"DONE","created_at":"2026-12-20T22:10:00Z","content":"You are a subagent auditing diffs."}',
            '{"step_index":1,"source":"MODEL","type":"PLANNER_RESPONSE","status":"DONE","created_at":"2026-12-20T22:10:05Z","content":"Found 3 issues in server.py."}',
        ]
        conv = parse_antigravity_jsonl(lines)
        self.assertTrue(conv.metadata["is_subagent"])
        self.assertEqual(len(conv.turns), 2)

    def test_detects_system_initiated_subagent_and_derives_readable_title(self) -> None:
        # Mirrors real Antigravity subagents (step 0 is SYSTEM_MESSAGE, zero USER_INPUT)
        sub_lines = [
            '{"step_index":0,"source":"SYSTEM","type":"SYSTEM_MESSAGE","status":"DONE","created_at":"2026-12-22T12:22:17Z","content":"<SYSTEM_MESSAGE>sender=parent-uuid content=Verify UI</SYSTEM_MESSAGE>"}',
            '{"step_index":1,"source":"MODEL","type":"PLANNER_RESPONSE","status":"DONE","created_at":"2026-12-22T12:22:25Z","content":"## Browser Verification Passed\\nAll 6 checks succeeded."}',
        ]
        sub_conv = parse_antigravity_jsonl(sub_lines)
        self.assertTrue(sub_conv.metadata["is_subagent"])
        # Even if shown via subagent toggle, title is readable (not "Antigravity 43a31818")
        self.assertEqual(sub_conv.title, "Browser Verification Passed")

        # Slash command + raw file path on lines 1-2 should skip to readable intent line
        goal_lines = [
            '{"step_index":0,"source":"USER_EXPLICIT","type":"USER_INPUT","status":"DONE","created_at":"2026-12-20T22:01:43Z","content":"<USER_REQUEST>\\n/goal\\n/Users/dev/kickoff.md\\nBuild the Alder MVP in /Users/dev/Projects/side_projects/alder\\n</USER_REQUEST>"}',
            '{"step_index":1,"source":"MODEL","type":"PLANNER_RESPONSE","status":"DONE","created_at":"2026-12-20T22:02:00Z","content":"Done!"}',
        ]
        goal_conv = parse_antigravity_jsonl(goal_lines)
        self.assertFalse(goal_conv.metadata["is_subagent"])
        self.assertTrue(goal_conv.title.startswith("Build the Alder MVP"))
        self.assertEqual(goal_conv.metadata["cwd"], "alder")


if __name__ == "__main__":
    unittest.main()
