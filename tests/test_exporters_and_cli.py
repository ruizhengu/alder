"""Unit tests for OKF v0.3 exporter, JSON Canvas 1.0 layout, follow-up handoffs, and CLI."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from alder.cli import main as cli_main
from alder.exporters import build_json_canvas, export_okf_bundle
from alder.followup import build_followup_handoff
from alder.models import (
    Conclusion,
    ConfidenceLevel,
    DecisionRationale,
    NodeStatus,
    OpenQuestion,
    ProvenanceRef,
    QuestionStatus,
    SourceTool,
    TopicNode,
    TopicTree,
)


def _sample_tree() -> TopicTree:
    p1 = ProvenanceRef(
        id="p1",
        source_tool=SourceTool.CHATGPT,
        conversation_id="conv_raft",
        conversation_title="Raft deep dive",
        turn_id="m_a1",
        turn_index=1,
        role="assistant",
        timestamp="2026-12-20T08:00:00Z",
        excerpt="Raft separates leader election, log replication, and safety.",
    )
    p2 = ProvenanceRef(
        id="p2",
        source_tool=SourceTool.CLAUDE_CODE,
        conversation_id="cc_01",
        conversation_title="Pre-Vote implementation",
        turn_id="a3",
        turn_index=3,
        role="assistant",
        timestamp="2026-12-20T09:30:00Z",
        excerpt="Pre-Vote prevents partitioned nodes from bumping cluster terms.",
    )
    return TopicTree(
        id="tree_consensus",
        title="Distributed Consensus Systems",
        description="Multi-tool research & implementation notes on Raft and consensus.",
        root_id="root",
        tags=["distributed-systems", "raft"],
        revision=4,
        created_at="2026-12-19T10:00:00Z",
        updated_at="2026-12-20T10:00:00Z",
        nodes=[
            TopicNode(
                id="root",
                parent_id=None,
                title="Distributed Consensus",
                summary="High-level comparison of consensus protocols.",
                source_tools=[SourceTool.CHATGPT, SourceTool.CLAUDE_CODE],
                provenance=[p1],
                conclusions=[
                    Conclusion(
                        id="c1",
                        text="Raft prioritizes understandability via strong leader invariants.",
                        confidence=ConfidenceLevel.HIGH,
                        provenance_ids=["p1"],
                    )
                ],
                decision_rationales=[
                    DecisionRationale(
                        id="r1",
                        decision="Adopt Raft over Multi-Paxos for internal metadata store",
                        rationale="Clearer log-matching proofs and simpler membership changes.",
                        alternatives_rejected=["Multi-Paxos", "Zab"],
                        provenance_ids=["p1"],
                    )
                ],
                pinned=True,
                status=NodeStatus.VERIFIED,
                tags=["consensus"],
            ),
            TopicNode(
                id="prevote",
                parent_id="root",
                title="Pre-Vote Extension",
                summary="Avoiding disruptive elections from isolated nodes.",
                source_tools=[SourceTool.CLAUDE_CODE],
                provenance=[p2],
                conclusions=[
                    Conclusion(
                        id="c2",
                        text="Pre-Vote probes quorum reachability without incrementing term.",
                        confidence=ConfidenceLevel.HIGH,
                        provenance_ids=["p2"],
                    )
                ],
                open_questions=[
                    OpenQuestion(
                        id="q1",
                        question="How does CheckQuorum interact with linearizable lease reads?",
                        status=QuestionStatus.OPEN,
                        provenance_ids=["p2"],
                    )
                ],
                tags=["raft", "prevote"],
            ),
            TopicNode(
                id="snapshots",
                parent_id="root",
                title="Log Compaction & Snapshots",
                summary="Bounding disk usage via InstallSnapshot RPC.",
                source_tools=[SourceTool.PERPLEXITY],
                open_questions=[
                    OpenQuestion(
                        id="q2",
                        question="When should follower catch-up switch from AppendEntries to InstallSnapshot?",
                        status=QuestionStatus.RESOLVED,
                        resolution="Whenever nextIndex falls behind the leader's lastIncludedIndex.",
                    )
                ],
            ),
            TopicNode(
                id="lease_reads",
                parent_id="prevote",
                title="ReadIndex vs Lease Reads",
                summary="Balancing read latency against clock drift assumptions.",
                source_tools=[SourceTool.CLAUDE],
            ),
        ],
    )


def _boxes_overlap(a: dict, b: dict) -> bool:
    return not (
        a["x"] + a["width"] <= b["x"]
        or b["x"] + b["width"] <= a["x"]
        or a["y"] + a["height"] <= b["y"]
        or b["y"] + b["height"] <= a["y"]
    )


class TestExportersAndCLI(unittest.TestCase):
    def test_okf_bundle_conforms_to_okf_v03_rules(self) -> None:
        tree = _sample_tree()
        with tempfile.TemporaryDirectory() as tmp:
            res = export_okf_bundle(tree, tmp)

            # Root index.md MUST have okf_version: "0.3" frontmatter
            root_idx_text = res.root_index.read_text(encoding="utf-8")
            self.assertTrue(root_idx_text.startswith("---\n"))
            self.assertIn('okf_version: "0.3"', root_idx_text)
            self.assertIn("Distributed Consensus Systems", root_idx_text)

            # Subdirectory topics/index.md MUST NOT have YAML frontmatter
            sub_idx_text = (Path(tmp) / "topics" / "index.md").read_text(encoding="utf-8")
            self.assertFalse(sub_idx_text.startswith("---"))

            # log.md MUST NOT have concept frontmatter and MUST have ISO 8601 date heading
            log_text = res.log_file.read_text(encoding="utf-8")
            self.assertFalse(log_text.startswith("---"))
            self.assertIn("## 2026-12-20", log_text)

            # Every topic file MUST have `type: "topic"` frontmatter and anchor
            self.assertEqual(len(res.topic_files), 4)
            prevote_md = res.topic_files["prevote"].read_text(encoding="utf-8")
            self.assertIn('type: "topic"', prevote_md)
            self.assertIn("[alder:node=tree_consensus/prevote]", prevote_md)
            self.assertIn("## Open Questions", prevote_md)
            self.assertIn("CheckQuorum", prevote_md)

            # JSON Canvas file exported and links to topics/*.md
            self.assertIsNotNone(res.canvas_file)
            canvas = json.loads(res.canvas_file.read_text(encoding="utf-8"))
            self.assertEqual(len(canvas["nodes"]), 4)
            self.assertEqual(len(canvas["edges"]), 3)
            self.assertTrue(all(n["type"] == "file" and n["file"].startswith("topics/") for n in canvas["nodes"]))

    def test_json_canvas_layout_has_zero_overlap_tb_and_lr(self) -> None:
        tree = _sample_tree()
        for direction in ("TB", "LR"):
            for mode in ("file", "text"):
                canvas = build_json_canvas(tree, mode=mode, direction=direction)
                nodes = canvas["nodes"]
                for i in range(len(nodes)):
                    for j in range(i + 1, len(nodes)):
                        self.assertFalse(
                            _boxes_overlap(nodes[i], nodes[j]),
                            f"Overlap detected in {direction}/{mode} between {nodes[i]['id']} and {nodes[j]['id']}",
                        )

    def test_honest_followup_handoff_rules(self) -> None:
        tree = _sample_tree()

        # Perplexity short prompt -> url_prefill
        pplx = build_followup_handoff(tree, "prevote", target_tool="perplexity", question="Explain CheckQuorum")
        self.assertEqual(pplx.handoff_mode, "url_prefill")
        self.assertIn("perplexity.ai/search?q=", pplx.launch_url)
        self.assertIn("[alder:node=tree_consensus/prevote]", pplx.prompt_text)

        # Claude.ai -> strictly copy_and_open (never ?q=)
        claude = build_followup_handoff(tree, "prevote", target_tool="claude", question="Explain CheckQuorum")
        self.assertEqual(claude.handoff_mode, "copy_and_open")
        self.assertEqual(claude.launch_url, "https://claude.ai/new")
        self.assertNotIn("?q=", claude.launch_url)

        # Gemini -> strictly copy_and_open
        gem = build_followup_handoff(tree, "prevote", target_tool="gemini", question="Explain CheckQuorum")
        self.assertEqual(gem.handoff_mode, "copy_and_open")
        self.assertNotIn("?q=", gem.launch_url)

        # ChatGPT long prompt -> falls back cleanly from url_prefill to copy_and_open
        long_q = "Compare clock drift bounds in detail. " * 90
        gpt_long = build_followup_handoff(tree, "prevote", target_tool="chatgpt", question=long_q)
        self.assertEqual(gpt_long.handoff_mode, "copy_and_open")
        self.assertEqual(gpt_long.launch_url, "https://chatgpt.com/")

        # Claude Code -> cli_command
        cc = build_followup_handoff(tree, "prevote", target_tool="claude_code", question="Check CheckQuorum in raft.py")
        self.assertEqual(cc.handoff_mode, "cli_command")
        self.assertTrue(cc.cli_command.startswith("claude "))

    def test_cli_validate_inspect_export_and_anchor(self) -> None:
        tree = _sample_tree()
        with tempfile.TemporaryDirectory() as tmp:
            tree_path = Path(tmp) / "tree.json"
            tree_path.write_text(json.dumps(tree.to_dict(), indent=2), encoding="utf-8")
            export_dir = Path(tmp) / "bundle"

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["validate", str(tree_path)])
            self.assertEqual(rc, 0)
            self.assertIn("OK:", buf.getvalue())

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["export", str(tree_path), "--out", str(export_dir), "--json"])
            self.assertEqual(rc, 0)
            out_json = json.loads(buf.getvalue())
            self.assertEqual(out_json["topic_count"], 4)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["anchor", str(tree_path), "--node", "prevote", "--tool", "claude", "--json"])
            self.assertEqual(rc, 0)
            handoff = json.loads(buf.getvalue())
            self.assertEqual(handoff["handoff_mode"], "copy_and_open")

    def test_okf_export_cleans_stale_topics_appends_log_and_avoids_id_collisions(self) -> None:
        from alder.exporters.okf import topic_filename

        # Collision-safe filenames for long IDs sharing a 24-char prefix
        n1 = TopicNode(id="shared_prefix_0123456789_alpha", parent_id="root", title="Same Title")
        n2 = TopicNode(id="shared_prefix_0123456789_beta", parent_id="root", title="Same Title")
        self.assertNotEqual(topic_filename(n1), topic_filename(n2))

        tree = _sample_tree()
        with tempfile.TemporaryDirectory() as tmp:
            export_okf_bundle(tree, tmp)
            # Remove a leaf node and bump revision; stale file must be cleaned and log.md appended
            tree.nodes = [n for n in tree.nodes if n.id != "lease_reads"]
            tree.revision = 5
            tree.updated_at = "2026-12-21T10:00:00Z"
            export_okf_bundle(tree, tmp)

            topic_md_files = [p.name for p in (Path(tmp) / "topics").glob("*.md") if p.name != "index.md"]
            self.assertEqual(len(topic_md_files), 3)
            self.assertFalse(any("lease_reads" in name for name in topic_md_files))

            log_text = (Path(tmp) / "log.md").read_text(encoding="utf-8")
            self.assertIn("## 2026-12-20", log_text)
            self.assertIn("## 2026-12-21", log_text)
            self.assertIn("revision 4", log_text)
            self.assertIn("revision 5", log_text)


if __name__ == "__main__":
    unittest.main()
