"""Unit tests for stateless local agent session discovery (`alder.discovery` + `alder scan`)."""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from alder.cli import main as cli_main
from alder.discovery import discover_local_sessions
from alder.models import SourceTool

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class TestLocalSessionDiscovery(unittest.TestCase):
    def _populate_mock_home(self, home: Path) -> None:
        # 1. Claude Code session
        cc_dir = home / ".claude" / "projects" / "-Users-dev-alder"
        cc_dir.mkdir(parents=True)
        shutil.copy(FIXTURES / "claude_code_session.jsonl", cc_dir / "cc_sess_01.jsonl")

        # 2. Codex CLI session
        cx_dir = home / ".codex" / "sessions" / "2026" / "12" / "20"
        cx_dir.mkdir(parents=True)
        shutil.copy(FIXTURES / "codex_rollout.jsonl", cx_dir / "rollout-2026-12-20-codex_01.jsonl")

        # 3. Antigravity top-level session + subagent session
        ag_main = home / ".gemini" / "antigravity" / "brain" / "main-uuid-01" / ".system_generated" / "logs"
        ag_main.mkdir(parents=True)
        shutil.copy(FIXTURES / "antigravity_transcript.jsonl", ag_main / "transcript.jsonl")
        shutil.copy(FIXTURES / "antigravity_transcript_full.jsonl", ag_main / "transcript_full.jsonl")

        ag_sub = home / ".gemini" / "antigravity" / "brain" / "sub-uuid-02" / ".system_generated" / "logs"
        ag_sub.mkdir(parents=True)
        (ag_sub / "transcript.jsonl").write_text(
            '{"step_index":0,"source":"USER_EXPLICIT","type":"USER_INPUT","status":"DONE","created_at":"2026-12-20T22:10:00Z","content":"Audit PR diffs."}\n'
            '{"step_index":1,"source":"MODEL","type":"PLANNER_RESPONSE","status":"DONE","created_at":"2026-12-20T22:10:05Z","content":"Decision: fix CORS header."}\n',
            encoding="utf-8",
        )

        # 4. Forbidden Cursor state.vscdb must NEVER be touched
        cur_bad = home / ".cursor" / "projects" / "alder" / "agent-transcripts"
        cur_bad.mkdir(parents=True)
        (cur_bad / "state.vscdb").write_bytes(b"SQLite format 3\x00")

    def test_discovers_all_three_default_agents_filters_subagents_and_skips_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self._populate_mock_home(home)

            # Default excludes Antigravity subagents
            sessions = discover_local_sessions(home=home)
            tools = {s.source_tool for s in sessions}
            self.assertEqual(tools, {SourceTool.CLAUDE_CODE, SourceTool.CODEX, SourceTool.ANTIGRAVITY})
            self.assertEqual(len(sessions), 3)
            self.assertTrue(all(not s.is_subagent for s in sessions))

            # Incremental stat skip returns 0 on second pass when unchanged
            prev_stats = {s.file_path: (s.mtime_ns, s.file_size) for s in sessions}
            second_pass = discover_local_sessions(home=home, previous_stats=prev_stats)
            self.assertEqual(second_pass, [])

            # Opt-in include_subagents surfaces the 4th session
            with_sub = discover_local_sessions(home=home, include_subagents=True)
            self.assertEqual(len(with_sub), 4)
            self.assertEqual(sum(1 for s in with_sub if s.is_subagent), 1)

    def test_cli_scan_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self._populate_mock_home(home)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["scan", "--home", str(home), "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(len(payload), 3)
            self.assertEqual(
                {item["source_tool"] for item in payload},
                {"claude_code", "codex", "antigravity"},
            )


if __name__ == "__main__":
    unittest.main()
