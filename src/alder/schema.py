"""Schema validation, EN/CJK token estimation, and Node Anchor utilities."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from alder.models import (
    SCHEMA_VERSION,
    PatchOpType,
    TopicTree,
    TreePatchBatch,
)

# Matches [alder:node=<tree_id>/<node_id>] or [alder:node=<node_id>]
_ANCHOR_RE = re.compile(
    r"\[alder:node=(?:(?P<tree_id>[A-Za-z0-9._-]+)/)?(?P<node_id>[A-Za-z0-9._-]+)\]"
)


class ValidationError(ValueError):
    """Raised when a TopicTree or TreePatchBatch violates v0.1 invariants."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


@dataclass(frozen=True, slots=True)
class NodeAnchor:
    node_id: str
    tree_id: str | None = None

    def format(self) -> str:
        return format_node_anchor(self.node_id, self.tree_id)


def format_node_anchor(node_id: str, tree_id: str | None = None) -> str:
    """Format a lightweight closed-loop Alder Node Anchor token."""
    clean_node = node_id.strip()
    if not clean_node:
        raise ValueError("node_id must be non-empty")
    if tree_id and tree_id.strip():
        return f"[alder:node={tree_id.strip()}/{clean_node}]"
    return f"[alder:node={clean_node}]"


def extract_node_anchors(text: str) -> list[NodeAnchor]:
    """Extract deduplicated NodeAnchor references in order of appearance."""
    seen: set[tuple[str | None, str]] = set()
    anchors: list[NodeAnchor] = []
    for match in _ANCHOR_RE.finditer(text or ""):
        tree_id = match.group("tree_id")
        node_id = match.group("node_id")
        key = (tree_id, node_id)
        if key not in seen:
            seen.add(key)
            anchors.append(NodeAnchor(node_id=node_id, tree_id=tree_id))
    return anchors


def _is_cjk_char(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3000 <= code <= 0x303F  # CJK Symbols and Punctuation
        or 0x3040 <= code <= 0x309F  # Hiragana
        or 0x30A0 <= code <= 0x30FF  # Katakana
        or 0x3400 <= code <= 0x4DBF  # CJK Unified Ideographs Extension A
        or 0x4E00 <= code <= 0x9FFF  # CJK Unified Ideographs
        or 0xAC00 <= code <= 0xD7AF  # Hangul Syllables
        or 0xF900 <= code <= 0xFAFF  # CJK Compatibility Ideographs
        or 0xFF00 <= code <= 0xFFEF  # Halfwidth and Fullwidth Forms
    )


def estimate_tokens(text: str) -> int:
    """Estimate token count conservatively for mixed EN/CJK text.

    Uses ~1.0 token/char for CJK scripts (matching Apple FoundationModels'
    4,096-token behavior) and ~3.5 chars/token for Latin/ASCII text.
    """
    if not text:
        return 0
    cjk_chars = 0
    other_chars = 0
    for ch in text:
        if _is_cjk_char(ch):
            cjk_chars += 1
        elif not ch.isspace():
            other_chars += 1
    # Account lightly for whitespace boundaries in Latin text
    whitespace_tokens = 0.0
    if other_chars > 0:
        whitespace_tokens = other_chars / 3.5
    return int(math.ceil(cjk_chars + whitespace_tokens))


def validate_topic_tree(tree: TopicTree | dict[str, Any]) -> list[str]:
    """Validate structural and semantic invariants of a TopicTree.

    Returns a list of error strings (empty list means valid).
    """
    errors: list[str] = []
    if isinstance(tree, dict):
        try:
            tree = TopicTree.from_dict(tree)
        except Exception as exc:
            return [f"Failed to deserialize TopicTree: {exc}"]

    if tree.schema_version != SCHEMA_VERSION:
        errors.append(
            f"Unsupported schema_version '{tree.schema_version}' (expected '{SCHEMA_VERSION}')"
        )
    if not tree.id.strip():
        errors.append("TopicTree.id must be non-empty")
    if not tree.title.strip():
        errors.append("TopicTree.title must be non-empty")
    if not tree.nodes:
        errors.append("TopicTree.nodes must contain at least a root node")
        return errors

    by_id: dict[str, Any] = {}
    root_candidates: list[str] = []

    for node in tree.nodes:
        if not node.id.strip():
            errors.append("TopicNode.id must be non-empty")
            continue
        if node.id in by_id:
            errors.append(f"Duplicate TopicNode.id '{node.id}'")
        by_id[node.id] = node

        if not node.title.strip():
            errors.append(f"Node '{node.id}' title must be non-empty")
        if node.parent_id is None:
            root_candidates.append(node.id)

        prov_ids = {p.id for p in node.provenance}
        if len(prov_ids) != len(node.provenance):
            errors.append(f"Node '{node.id}' contains duplicate provenance IDs")

        for c in node.conclusions:
            if not c.text.strip():
                errors.append(f"Node '{node.id}' conclusion '{c.id}' has empty text")
            for pid in c.provenance_ids:
                if pid not in prov_ids:
                    errors.append(
                        f"Node '{node.id}' conclusion '{c.id}' references unknown provenance_id '{pid}'"
                    )

        for r in node.decision_rationales:
            if not r.decision.strip() or not r.rationale.strip():
                errors.append(f"Node '{node.id}' decision_rationale '{r.id}' requires decision and rationale")
            for pid in r.provenance_ids:
                if pid not in prov_ids:
                    errors.append(
                        f"Node '{node.id}' decision_rationale '{r.id}' references unknown provenance_id '{pid}'"
                    )

        for q in node.open_questions:
            if not q.question.strip():
                errors.append(f"Node '{node.id}' open_question '{q.id}' has empty question")
            for pid in q.provenance_ids:
                if pid not in prov_ids:
                    errors.append(
                        f"Node '{node.id}' open_question '{q.id}' references unknown provenance_id '{pid}'"
                    )

    if tree.root_id not in by_id:
        errors.append(f"TopicTree.root_id '{tree.root_id}' does not exist in nodes")
    else:
        if by_id[tree.root_id].parent_id is not None:
            errors.append(f"Root node '{tree.root_id}' must have parent_id=None")

    if len(root_candidates) != 1:
        errors.append(
            f"TopicTree must have exactly one root node (parent_id=None), found {len(root_candidates)}"
        )

    # Check parent pointers and cycles
    for node in tree.nodes:
        if node.parent_id is None:
            continue
        if node.parent_id not in by_id:
            errors.append(f"Node '{node.id}' references missing parent_id '{node.parent_id}'")
            continue
        visited: set[str] = {node.id}
        curr_parent = node.parent_id
        while curr_parent is not None:
            if curr_parent in visited:
                errors.append(f"Cycle detected involving node '{node.id}'")
                break
            visited.add(curr_parent)
            parent_node = by_id.get(curr_parent)
            if parent_node is None:
                break
            curr_parent = parent_node.parent_id

    return errors


def validate_patch_batch(batch: TreePatchBatch | dict[str, Any]) -> list[str]:
    """Validate a TreePatchBatch against the 5 typed patch ops contract."""
    errors: list[str] = []
    if isinstance(batch, dict):
        try:
            batch = TreePatchBatch.from_dict(batch)
        except Exception as exc:
            return [f"Failed to deserialize TreePatchBatch: {exc}"]

    if batch.schema_version != SCHEMA_VERSION:
        errors.append(
            f"Unsupported schema_version '{batch.schema_version}' (expected '{SCHEMA_VERSION}')"
        )
    if not batch.batch_id.strip():
        errors.append("TreePatchBatch.batch_id must be non-empty")
    if not batch.tree_id.strip():
        errors.append("TreePatchBatch.tree_id must be non-empty")

    required_by_op: dict[PatchOpType, tuple[str, ...]] = {
        PatchOpType.ADD_NODE: ("parent_id", "title"),
        PatchOpType.UPDATE_CONCLUSION: ("node_id", "text"),
        PatchOpType.ADD_OPEN_QUESTION: ("node_id", "question"),
        PatchOpType.RESOLVE_QUESTION: ("node_id", "question_id", "resolution"),
        PatchOpType.ATTACH_PROVENANCE: ("node_id", "provenance"),
    }

    for idx, op in enumerate(batch.operations):
        required = required_by_op[op.op]
        for field_name in required:
            val = op.payload.get(field_name)
            if val is None or (isinstance(val, str) and not val.strip()):
                errors.append(
                    f"Operation[{idx}] ({op.op.value}) missing required field '{field_name}'"
                )
            elif field_name == "provenance" and (not isinstance(val, list) or len(val) == 0):
                errors.append(
                    f"Operation[{idx}] ({op.op.value}) 'provenance' must be a non-empty list"
                )

    return errors
