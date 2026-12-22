"""End-to-end subprocess stdio tests for the local `alder-mcp` server."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from alder.exporters import export_okf_bundle
from alder.models import (
    Conclusion,
    ConfidenceLevel,
    DecisionRationale,
    OpenQuestion,
    ProvenanceRef,
    QuestionStatus,
    SourceTool,
    TopicNode,
    TopicTree,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_tree() -> TopicTree:
    prov = ProvenanceRef(
        id="p1",
        source_tool=SourceTool.CHATGPT,
        conversation_id="conv_1",
        turn_id="t1",
        role="assistant",
        excerpt="Pre-Vote 阶段不递增 term，避免网络分区导致的任期膨胀。",
    )
    return TopicTree(
        id="tree_raft",
        title="Raft Consensus Study",
        description="Notes across ChatGPT and Claude Code.",
        root_id="root",
        nodes=[
            TopicNode(
                id="root",
                parent_id=None,
                title="Raft Overview",
                summary="Leader-based consensus protocol.",
                source_tools=[SourceTool.CHATGPT],
                provenance=[prov],
                conclusions=[
                    Conclusion(
                        id="c1",
                        text="Pre-Vote 阶段不递增 term，避免孤立节点破坏集群。",
                        confidence=ConfidenceLevel.HIGH,
                        provenance_ids=["p1"],
                    )
                ],
                decision_rationales=[
                    DecisionRationale(
                        id="r1",
                        decision="Use Pre-Vote by default",
                        rationale="Eliminates disruptive elections after asymmetric partitions.",
                        provenance_ids=["p1"],
                    )
                ],
                open_questions=[
                    OpenQuestion(
                        id="q1",
                        question="How should ReadIndex behave during leader step-down?",
                        status=QuestionStatus.OPEN,
                        provenance_ids=["p1"],
                    )
                ],
            )
        ],
    )


def _run_mcp_exchange(export_dir: Path, requests: list[dict]) -> list[dict]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    stdin_payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "alder.mcp_server", "--dir", str(export_dir)],
        input=stdin_payload,
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
        check=True,
    )
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


class TestStdioMCPServer(unittest.TestCase):
    def test_stdio_lifecycle_tools_and_resources(self) -> None:
        tree = _make_tree()
        with tempfile.TemporaryDirectory() as tmp:
            bundle_dir = Path(tmp) / "raft"
            export_okf_bundle(tree, bundle_dir)

            responses = _run_mcp_exchange(
                Path(tmp),
                [
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
                    },
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "list_topic_trees", "arguments": {}},
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {
                            "name": "get_node_context",
                            "arguments": {"tree_id": "tree_raft", "node_id": "root"},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {
                            "name": "search_conclusions",
                            "arguments": {"query": "孤立节点"},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "tools/call",
                        "params": {
                            "name": "search_conclusions",
                            "arguments": {"query": "Pre-Vote"},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "tools/call",
                        "params": {"name": "get_open_questions", "arguments": {}},
                    },
                    {"jsonrpc": "2.0", "id": 8, "method": "resources/list"},
                    {
                        "jsonrpc": "2.0",
                        "id": 9,
                        "method": "resources/read",
                        "params": {"uri": "alder://trees/tree_raft"},
                    },
                ],
            )

            by_id = {r["id"]: r for r in responses}
            self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "alder-mcp")

            tool_names = {t["name"] for t in by_id[2]["result"]["tools"]}
            self.assertEqual(
                tool_names,
                {"list_topic_trees", "get_node_context", "search_conclusions", "get_open_questions"},
            )

            trees = json.loads(by_id[3]["result"]["content"][0]["text"])
            self.assertEqual(len(trees), 1)
            self.assertEqual(trees[0]["tree_id"], "tree_raft")

            ctx = json.loads(by_id[4]["result"]["content"][0]["text"])
            self.assertEqual(ctx["anchor"], "[alder:node=tree_raft/root]")
            self.assertEqual(len(ctx["conclusions"]), 1)

            cjk_only_hits = json.loads(by_id[5]["result"]["content"][0]["text"])
            self.assertEqual(len(cjk_only_hits), 1)
            self.assertIn("孤立节点", cjk_only_hits[0]["text"])

            cjk_hits = json.loads(by_id[6]["result"]["content"][0]["text"])
            self.assertGreaterEqual(len(cjk_hits), 2)

            open_qs = json.loads(by_id[7]["result"]["content"][0]["text"])
            self.assertEqual(len(open_qs), 1)
            self.assertIn("ReadIndex", open_qs[0]["question"])

            res_list = by_id[8]["result"]["resources"]
            self.assertEqual(res_list[0]["uri"], "alder://trees/tree_raft")

            res_read = by_id[9]["result"]["contents"][0]["text"]
            self.assertIn('okf_version: "0.3"', res_read)

    def test_reads_plain_okf_markdown_without_json_snapshot(self) -> None:
        tree = _make_tree()
        with tempfile.TemporaryDirectory() as tmp:
            export_okf_bundle(tree, Path(tmp), include_json=False)
            self.assertFalse((Path(tmp) / "alder-tree.json").exists())

            responses = _run_mcp_exchange(
                Path(tmp),
                [
                    [],  # Non-dict JSON must return -32600 instead of crashing
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "list_topic_trees", "arguments": {}},
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "get_node_context",
                            "arguments": {"tree_id": "tree_raft", "node_id": "root"},
                        },
                    },
                ],
            )
            self.assertEqual(responses[0]["error"]["code"], -32600)
            trees = json.loads(responses[1]["result"]["content"][0]["text"])
            self.assertEqual(trees[0]["tree_id"], "tree_raft")
            ctx = json.loads(responses[2]["result"]["content"][0]["text"])
            self.assertEqual(ctx["conclusions"][0]["confidence"], "high")
            self.assertEqual(len(ctx["decision_rationales"]), 1)
            self.assertEqual(len(ctx["provenance"]), 1)


if __name__ == "__main__":
    unittest.main()
