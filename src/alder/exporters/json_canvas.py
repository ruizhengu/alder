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
    """Compute guaranteed non-overlapping hierarchical coordinates for every node."""
    children_map: dict[str, list[TopicNode]] = {}
    for node in tree.nodes:
        if node.parent_id is not None:
            children_map.setdefault(node.parent_id, []).append(node)

    positions: dict[str, tuple[int, int]] = {}

    if direction.upper() == "LR":
        # Subtree vertical spans for left-to-right layout
        span_cache: dict[str, int] = {}

        def _vspan(nid: str) -> int:
            kids = children_map.get(nid, [])
            own = heights[nid]
            if not kids:
                span_cache[nid] = own
                return own
            kids_total = sum(_vspan(k.id) for k in kids) + V_GAP * (len(kids) - 1)
            span_cache[nid] = max(own, kids_total)
            return span_cache[nid]

        _vspan(tree.root_id)

        def _place_lr(nid: str, depth: int, top_y: int) -> None:
            span = span_cache[nid]
            h = heights[nid]
            x = depth * (NODE_WIDTH + H_GAP)
            y = top_y + (span - h) // 2
            positions[nid] = (int(x), int(y))

            kids = children_map.get(nid, [])
            if not kids:
                return
            kids_total = sum(span_cache[k.id] for k in kids) + V_GAP * (len(kids) - 1)
            cursor_y = top_y + (span - kids_total) // 2
            for k in kids:
                _place_lr(k.id, depth + 1, cursor_y)
                cursor_y += span_cache[k.id] + V_GAP

        _place_lr(tree.root_id, 0, 0)
        return positions

    # Default TB (top-to-bottom) layout with per-depth Y bands so tall cards never overlap rows
    depth_max_height: dict[int, int] = {}
    for node, depth in tree.walk_preorder():
        depth_max_height[depth] = max(depth_max_height.get(depth, 0), heights[node.id])

    depth_y: dict[int, int] = {}
    running_y = 0
    for d in sorted(depth_max_height):
        depth_y[d] = running_y
        running_y += depth_max_height[d] + V_GAP

    hspan_cache: dict[str, int] = {}

    def _hspan(nid: str) -> int:
        kids = children_map.get(nid, [])
        if not kids:
            hspan_cache[nid] = NODE_WIDTH
            return NODE_WIDTH
        kids_total = sum(_hspan(k.id) for k in kids) + H_GAP * (len(kids) - 1)
        hspan_cache[nid] = max(NODE_WIDTH, kids_total)
        return hspan_cache[nid]

    _hspan(tree.root_id)

    def _place_tb(nid: str, depth: int, left_x: int) -> None:
        span = hspan_cache[nid]
        x = left_x + (span - NODE_WIDTH) // 2
        y = depth_y[depth]
        positions[nid] = (int(x), int(y))

        kids = children_map.get(nid, [])
        if not kids:
            return
        kids_total = sum(hspan_cache[k.id] for k in kids) + H_GAP * (len(kids) - 1)
        cursor_x = left_x + (span - kids_total) // 2
        for k in kids:
            _place_tb(k.id, depth + 1, cursor_x)
            cursor_x += hspan_cache[k.id] + H_GAP

    _place_tb(tree.root_id, 0, 0)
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
