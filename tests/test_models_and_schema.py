"""Unit tests for Alder v0.1 domain models, schema validation, token budgeting, and anchors."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from alder.models import (
    Conclusion,
    ConfidenceLevel,
    DecisionRationale,
    NodeStatus,
    OpenQuestion,
    PatchOpType,
    ProvenanceRef,
    QuestionStatus,
    SourceTool,
    TopicNode,
    TopicTree,
    TreePatchBatch,
    TreePatchOp,
)
from alder.schema import (
    estimate_tokens,
    extract_node_anchors,
    format_node_anchor,
    validate_patch_batch,
    validate_topic_tree,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_sample_tree() -> TopicTree:
    prov = ProvenanceRef(
        id="prov_1",
        source_tool=SourceTool.CHATGPT,
        conversation_id="conv_1",
        conversation_title="SQLite FTS5 vs Vector Search",
        turn_id="turn_2",
        turn_index=2,
        role="assistant",
        timestamp="2026-12-20T12:00:00Z",
        excerpt="FTS5 with BM25 provides deterministic sub-millisecond retrieval locally.",
    )
    root = TopicNode(
        id="root",
        parent_id=None,
        title="Local Retrieval Architecture",
        summary="Comparing local search indices for Alder v0.1.",
        source_tools=[SourceTool.CHATGPT, SourceTool.CLAUDE_CODE],
        provenance=[prov],
        conclusions=[
            Conclusion(
                id="c_1",
                text="SQLite FTS5 covers v0.1 top-5 candidate node retrieval with zero native vector dependencies.",
                confidence=ConfidenceLevel.HIGH,
                provenance_ids=["prov_1"],
            )
        ],
        decision_rationales=[
            DecisionRationale(
                id="r_1",
                decision="Use SQLite FTS5 instead of local vector embeddings in v0.1",
                rationale="Eliminates embedding model downloads and keeps indexing instant and deterministic.",
                alternatives_rejected=["sqlite-vec + ONNX MiniLM", "ChromaDB"],
                provenance_ids=["prov_1"],
            )
        ],
        open_questions=[
            OpenQuestion(
                id="q_1",
                question="Does unicode61 tokenizer degrade CJK substring recall without trigram?",
                status=QuestionStatus.OPEN,
                provenance_ids=["prov_1"],
            )
        ],
        status=NodeStatus.VERIFIED,
        pinned=True,
        tags=["sqlite", "fts5"],
    )
    child = TopicNode(
        id="cjk_tokenization",
        parent_id="root",
        title="CJK Tokenization",
        summary="Handling Chinese/Japanese/Korean search in SQLite FTS5.",
        source_tools=[SourceTool.CLAUDE_CODE],
    )
    return TopicTree(
        id="tree_retrieval",
        title="Local Retrieval Architecture",
        description="Design notes for v0.1 retrieval.",
        root_id="root",
        nodes=[root, child],
        tags=["architecture"],
    )


class TestModelsAndSchema(unittest.TestCase):
    def test_topic_tree_round_trip_and_traversal(self) -> None:
        tree = _make_sample_tree()
        raw = tree.to_dict()
        restored = TopicTree.from_dict(raw)

        self.assertEqual(restored.id, tree.id)
        self.assertEqual(len(restored.nodes), 2)
        self.assertEqual(validate_topic_tree(restored), [])
        self.assertEqual(restored.depth_of("root"), 0)
        self.assertEqual(restored.depth_of("cjk_tokenization"), 1)
        self.assertEqual([n.id for n, _ in restored.walk_preorder()], ["root", "cjk_tokenization"])
        self.assertEqual(restored.all_source_tools(), [SourceTool.CHATGPT, SourceTool.CLAUDE_CODE])

    def test_detects_cycle_and_broken_provenance(self) -> None:
        tree = _make_sample_tree()
        # Introduce broken provenance reference
        tree.nodes[0].conclusions[0].provenance_ids.append("prov_missing")
        # Introduce cycle between two child nodes
        tree.nodes.append(TopicNode(id="a", parent_id="b", title="Node A"))
        tree.nodes.append(TopicNode(id="b", parent_id="a", title="Node B"))

        errors = validate_topic_tree(tree)
        self.assertTrue(any("prov_missing" in e for e in errors))
        self.assertTrue(any("Cycle detected" in e for e in errors))

    def test_patch_batch_validation(self) -> None:
        batch = TreePatchBatch(
            batch_id="batch_01",
            tree_id="tree_retrieval",
            operations=[
                TreePatchOp(
                    op=PatchOpType.ADD_NODE,
                    payload={"parent_id": "root", "title": "Trigram Tokenizer"},
                ),
                TreePatchOp(
                    op=PatchOpType.UPDATE_CONCLUSION,
                    payload={"node_id": "root", "text": "Use FTS5 trigram for CJK."},
                ),
                TreePatchOp(
                    op=PatchOpType.ADD_OPEN_QUESTION,
                    payload={"node_id": "root", "question": "What is the index size overhead?"},
                ),
                TreePatchOp(
                    op=PatchOpType.RESOLVE_QUESTION,
                    payload={
                        "node_id": "root",
                        "question_id": "q_1",
                        "resolution": "FTS5 trigram handles CJK cleanly.",
                    },
                ),
                TreePatchOp(
                    op=PatchOpType.ATTACH_PROVENANCE,
                    payload={"node_id": "root", "provenance": [{"id": "prov_2"}]},
                ),
            ],
        )
        self.assertEqual(validate_patch_batch(batch), [])

        bad = TreePatchBatch(
            batch_id="batch_bad",
            tree_id="tree_retrieval",
            operations=[
                TreePatchOp(op=PatchOpType.ATTACH_PROVENANCE, payload={"node_id": "root", "provenance": []})
            ],
        )
        self.assertTrue(len(validate_patch_batch(bad)) > 0)

    def test_en_cjk_token_estimator(self) -> None:
        en_text = "Incremental tree patch synthesis for local AI chats."
        cjk_text = "用于本地多工具对话的增量主题树综合引擎"  # 18 CJK chars

        en_tokens = estimate_tokens(en_text)
        cjk_tokens = estimate_tokens(cjk_text)

        # Latin ~3.5 chars/token, CJK ~1.0 char/token
        self.assertLess(en_tokens, len(en_text) // 2)
        self.assertGreaterEqual(cjk_tokens, 18)
        self.assertEqual(estimate_tokens(""), 0)

    def test_node_anchor_format_and_extract(self) -> None:
        anchor = format_node_anchor("cjk_tokenization", "tree_retrieval")
        self.assertEqual(anchor, "[alder:node=tree_retrieval/cjk_tokenization]")

        prompt = (
            f"Follow up on {anchor} and also compare with [alder:node=root]. "
            f"Duplicate {anchor} should deduplicate."
        )
        extracted = extract_node_anchors(prompt)
        self.assertEqual(len(extracted), 2)
        self.assertEqual(extracted[0].tree_id, "tree_retrieval")
        self.assertEqual(extracted[0].node_id, "cjk_tokenization")
        self.assertIsNone(extracted[1].tree_id)
        self.assertEqual(extracted[1].node_id, "root")

    def test_json_schema_files_are_valid_json(self) -> None:
        for rel in ("spec/topic-tree.schema.json", "spec/tree-patch.schema.json"):
            data = json.loads((REPO_ROOT / rel).read_text(encoding="utf-8"))
            self.assertIn("$schema", data)
            self.assertIn("properties", data)


if __name__ == "__main__":
    unittest.main()
