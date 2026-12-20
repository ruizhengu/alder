"""Stateless parser for ChatGPT official `conversations.json` exports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from alder.models import SourceTool
from alder.parsers.base import Conversation, NoiseReport, Turn, unix_to_iso
from alder.parsers.noise_filter import NoiseFilterConfig, apply_noise_filter
from alder.schema import NodeAnchor, estimate_tokens, extract_node_anchors


def _extract_part_text(parts: list[Any]) -> str:
    chunks: list[str] = []
    for part in parts:
        if isinstance(part, str):
            if part.strip():
                chunks.append(part)
        elif isinstance(part, dict):
            # Multimodal text or transcription fields
            text_val = part.get("text") or part.get("content") or part.get("transcript")
            if isinstance(text_val, str) and text_val.strip():
                chunks.append(text_val)
    return "\n".join(chunks).strip()


def _parse_single_conversation(
    raw: dict[str, Any],
    *,
    source_path: str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    conv_id = str(raw.get("id") or raw.get("conversation_id") or "chatgpt_conv")
    title = str(raw.get("title") or "Untitled ChatGPT Conversation").strip()
    mapping: dict[str, Any] = raw.get("mapping") or {}
    current_node = raw.get("current_node")

    # Walk active lineage from current_node back to root
    lineage: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor = current_node
    while cursor and cursor in mapping and cursor not in seen:
        seen.add(cursor)
        node = mapping[cursor]
        lineage.append(node)
        cursor = node.get("parent")
    lineage.reverse()

    # Fallback if current_node missing: traverse mapping in insertion order
    if not lineage and mapping:
        lineage = list(mapping.values())

    branch_points = sum(
        1 for node in mapping.values() if isinstance(node.get("children"), list) and len(node["children"]) > 1
    )

    turns: list[Turn] = []
    anchors: list[NodeAnchor] = []
    seen_anchors: set[tuple[str | None, str]] = set()

    raw_events = len(lineage)
    dropped_events = 0
    tool_blocks_stripped = 0
    thinking_blocks_stripped = 0
    raw_chars = 0
    tokens_before = 0

    for node in lineage:
        msg = node.get("message")
        if not isinstance(msg, dict):
            dropped_events += 1
            continue

        author = msg.get("author") or {}
        role = str(author.get("role") or "")
        metadata = msg.get("metadata") or {}
        content = msg.get("content") or {}
        content_type = str(content.get("content_type") or "text")

        parts = content.get("parts") if isinstance(content.get("parts"), list) else []
        raw_text = _extract_part_text(parts)
        if not raw_text and isinstance(content.get("text"), str):
            raw_text = content["text"].strip()

        raw_chars += len(raw_text)
        tokens_before += estimate_tokens(raw_text)

        if metadata.get("is_visually_hidden_from_conversation"):
            dropped_events += 1
            continue

        if role == "tool" or content_type in {"execution_output", "tether_browsing_display", "code"}:
            tool_blocks_stripped += 1
            dropped_events += 1
            continue

        if content_type in {"thoughts", "reasoning_recap"}:
            thinking_blocks_stripped += 1
            dropped_events += 1
            continue

        if role not in {"user", "assistant"} or not raw_text:
            dropped_events += 1
            continue

        if role == "user":
            for anchor in extract_node_anchors(raw_text):
                key = (anchor.tree_id, anchor.node_id)
                if key not in seen_anchors:
                    seen_anchors.add(key)
                    anchors.append(anchor)

        turns.append(
            Turn(
                id=str(msg.get("id") or node.get("id") or f"turn_{len(turns)}"),
                index=len(turns),
                role=role,
                text=raw_text,
                timestamp=unix_to_iso(msg.get("create_time")),
                model=metadata.get("model_slug"),
                raw_chars=len(raw_text),
                retained_chars=len(raw_text),
            )
        )

    conv = Conversation(
        id=conv_id,
        title=title,
        source_tool=SourceTool.CHATGPT,
        turns=turns,
        created_at=unix_to_iso(raw.get("create_time")),
        updated_at=unix_to_iso(raw.get("update_time")),
        source_path=source_path,
        anchors=anchors,
        noise_report=NoiseReport(
            raw_events=raw_events,
            retained_turns=len(turns),
            dropped_events=dropped_events,
            tool_blocks_stripped=tool_blocks_stripped,
            thinking_blocks_stripped=thinking_blocks_stripped,
            raw_chars=raw_chars,
            retained_chars=sum(len(t.text) for t in turns),
            estimated_tokens_before=tokens_before,
            estimated_tokens_after=sum(estimate_tokens(t.text) for t in turns),
        ),
        metadata={"branch_points": branch_points, "total_mapping_nodes": len(mapping)},
    )
    if filter_noise:
        conv = apply_noise_filter(conv, noise_config)
    return conv


def parse_chatgpt_export(
    data: list[dict[str, Any]] | dict[str, Any],
    *,
    source_path: str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> list[Conversation]:
    """Parse a ChatGPT `conversations.json` payload into normalized Conversations."""
    items = [data] if isinstance(data, dict) else list(data)
    return [
        _parse_single_conversation(
            item,
            source_path=source_path,
            filter_noise=filter_noise,
            noise_config=noise_config,
        )
        for item in items
        if isinstance(item, dict) and "mapping" in item
    ]


def parse_chatgpt_file(
    path: str | Path,
    *,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> list[Conversation]:
    p = Path(path)
    raw = json.loads(p.read_text(encoding="utf-8"))
    return parse_chatgpt_export(
        raw,
        source_path=str(p),
        filter_noise=filter_noise,
        noise_config=noise_config,
    )
