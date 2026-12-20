"""Deterministic JSON Canvas 1.0 (`jsoncanvas.org`) exporter with non-overlapping tree layout."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from alder.models import NodeStatus, QuestionStatus, TopicNode, TopicTree
from alder.schema import ValidationError, validate_topic_tree

NODE_WIDTH = 340
H_GAP = 64
V_GAP = 90


def _estimate_card_height(node: TopicNode, mode: str) -> int:
    if mode == "file":
        base = 220
        extra = min(4, len(node.conclusions)) * 28 + min(3, len(node.open_questions)) * 22
        return min(420, base + extra)
    lines = 3
    if node.summary:
        lines += max(1, len(node.summary) // 42)
    lines += sum(max(1, len(c.text) // 42) for c in node.conclusions[:5])
    lines += sum(max(1, len(q.question) // 42) for q in node.open_questions[:4])
    return max(160, min(480, 70 + lines * 22))


def _node_color(node: TopicNode, is_root: bool) -> str:
    """Map TopicNode semantics to JSON Canvas 1.0 color presets ('1'..'6')."""
    if is_root:
        return "4"  # yellow / root anchor
    if node.pinned or node.status == NodeStatus.VERIFIED:
        return "5"  # cyan / verified or pinned
    if any(q.status == QuestionStatus.OPEN for q in node.open_questions):
        return "2"  # orange / has open questions
    return "6"  # purple / active branch


def _render_text_card(node: TopicNode) -> str:
    parts = [f"### {node.title}"]
    if node.source_tools:
        parts.append("`" + "` `".join(t.value for t in node.source_tools) + "`")
    if node.summary:
        parts.append(node.summary)
    if node.conclusions:
        parts.append("**Conclusions**")
        for c in node.conclusions[:4]:
            parts.append(f"- {c.text}")
    open_qs = [q for q in node.open_questions if q.status == QuestionStatus.OPEN]
    if open_qs:
        parts.append("**Open Questions**")
        for q in open_qs[:3]:
            parts.append(f"- [ ] {q.question}")
    return "\n\n".join(parts)


def _compute_tree_positions(
    tree: TopicTree,
    heights: dict[str, int],
    *,
    direction: str = "TB",
) -> dict[str, tuple[int, int]]:
    """Compute guaranteed non-overlapping hierarchical coordinates for TB or LR layout."""
    is_lr = direction.upper() == "LR"
    children_map: dict[str, list[TopicNode]] = {}
    for node in tree.nodes:
        if node.parent_id is not None:
            children_map.setdefault(node.parent_id, []).append(node)

    # Primary axis = depth progression (X for LR, Y for TB)
    # Cross axis = sibling spread (Y for LR, X for TB)
    cross_gap = V_GAP if is_lr else H_GAP
    own_cross = (lambda nid: heights[nid]) if is_lr else (lambda _nid: NODE_WIDTH)

    if is_lr:
        depth_primary = lambda d: d * (NODE_WIDTH + H_GAP)
    else:
        depth_max_h: dict[int, int] = {}
        for node, depth in tree.walk_preorder():
            depth_max_h[depth] = max(depth_max_h.get(depth, 0), heights[node.id])
        depth_y: dict[int, int] = {}
        running = 0
        for d in sorted(depth_max_h):
            depth_y[d] = running
            running += depth_max_h[d] + V_GAP
        depth_primary = lambda d: depth_y[d]

    span_cache: dict[str, int] = {}

    def _span(nid: str) -> int:
        kids = children_map.get(nid, [])
        own = own_cross(nid)
        if not kids:
            span_cache[nid] = own
            return own
        kids_total = sum(_span(k.id) for k in kids) + cross_gap * (len(kids) - 1)
        span_cache[nid] = max(own, kids_total)
        return span_cache[nid]

    _span(tree.root_id)

    positions: dict[str, tuple[int, int]] = {}

    def _place(nid: str, depth: int, cross_start: int) -> None:
        span = span_cache[nid]
        primary = depth_primary(depth)
        cross = cross_start + (span - own_cross(nid)) // 2
        positions[nid] = (int(primary), int(cross)) if is_lr else (int(cross), int(primary))

        kids = children_map.get(nid, [])
        if not kids:
            return
        kids_total = sum(span_cache[k.id] for k in kids) + cross_gap * (len(kids) - 1)
        cursor = cross_start + (span - kids_total) // 2
        for k in kids:
            _place(k.id, depth + 1, cursor)
            cursor += span_cache[k.id] + cross_gap

    _place(tree.root_id, 0, 0)
    return positions


def build_json_canvas(
    tree: TopicTree,
    *,
    mode: str = "file",
    topic_file_map: dict[str, str] | None = None,
    direction: str = "TB",
) -> dict[str, Any]:
    """Build a valid JSON Canvas 1.0 dictionary from a TopicTree."""
    errors = validate_topic_tree(tree)
    if errors:
        raise ValidationError(errors)

    if mode not in {"file", "text"}:
        raise ValueError(f"Unsupported canvas mode '{mode}' (expected 'file' or 'text')")

    heights = {node.id: _estimate_card_height(node, mode) for node in tree.nodes}
    positions = _compute_tree_positions(tree, heights, direction=direction)

    canvas_nodes: list[dict[str, Any]] = []
    canvas_edges: list[dict[str, Any]] = []

    from_side = "right" if direction.upper() == "LR" else "bottom"
    to_side = "left" if direction.upper() == "LR" else "top"

    for node, _ in tree.walk_preorder():
        x, y = positions[node.id]
        entry: dict[str, Any] = {
            "id": node.id,
            "x": x,
            "y": y,
            "width": NODE_WIDTH,
            "height": heights[node.id],
            "color": _node_color(node, is_root=(node.id == tree.root_id)),
        }
        if mode == "file" and topic_file_map and node.id in topic_file_map:
            entry["type"] = "file"
            entry["file"] = topic_file_map[node.id]
        else:
            entry["type"] = "text"
            entry["text"] = _render_text_card(node)
        canvas_nodes.append(entry)

        if node.parent_id is not None:
            canvas_edges.append(
                {
                    "id": f"edge_{node.parent_id}_to_{node.id}",
                    "fromNode": node.parent_id,
                    "fromSide": from_side,
                    "toNode": node.id,
                    "toSide": to_side,
                    "toEnd": "arrow",
                }
            )

    return {
        "nodes": canvas_nodes,
        "edges": canvas_edges,
    }


def export_json_canvas(
    tree: TopicTree,
    output_path: str | Path,
    *,
    mode: str = "file",
    topic_file_map: dict[str, str] | None = None,
    direction: str = "TB",
) -> Path:
    """Write a deterministic JSON Canvas 1.0 `.canvas` file."""
    payload = build_json_canvas(
        tree,
        mode=mode,
        topic_file_map=topic_file_map,
        direction=direction,
    )
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target
