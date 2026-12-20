"""Stateless parser for Claude official `conversations.json` exports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from alder.models import SourceTool
from alder.parsers.base import Conversation, NoiseReport, Turn
from alder.parsers.noise_filter import NoiseFilterConfig, apply_noise_filter
from alder.schema import NodeAnchor, estimate_tokens, extract_node_anchors


def _extract_claude_message(msg: dict[str, Any]) -> tuple[str, int, bool, int]:
    """Return (text, tool_blocks_stripped, thinking_stripped, raw_chars)."""
    blocks = msg.get("content")
    text_parts: list[str] = []
    tool_stripped = 0
    thinking_stripped = False
    raw_chars = 0

    if isinstance(blocks, list) and blocks:
        for block in blocks:
            if not isinstance(block, dict):
                continue
            btype = str(block.get("type") or "")
            if btype == "text":
                t = str(block.get("text") or "")
                raw_chars += len(t)
                if t.strip():
                    text_parts.append(t.strip())
            elif btype == "thinking":
                thinking_stripped = True
                raw_chars += len(str(block.get("thinking") or block.get("text") or ""))
            elif btype in {"tool_use", "tool_result"}:
                tool_stripped += 1
                raw_chars += len(json.dumps(block, ensure_ascii=False))
    else:
        legacy = str(msg.get("text") or "").strip()
        raw_chars = len(legacy)
        if legacy:
            text_parts.append(legacy)

    return "\n\n".join(text_parts).strip(), tool_stripped, thinking_stripped, raw_chars


def _parse_single_claude_conversation(
    raw: dict[str, Any],
    *,
    source_path: str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    conv_id = str(raw.get("uuid") or raw.get("id") or "claude_conv")
    title = str(raw.get("name") or raw.get("title") or "Untitled Claude Conversation").strip()
    messages = raw.get("chat_messages") or []

    turns: list[Turn] = []
    anchors: list[NodeAnchor] = []
    seen_anchors: set[tuple[str | None, str]] = set()

    raw_events = len(messages)
    dropped_events = 0
    tool_blocks_stripped = 0
    thinking_blocks_stripped = 0
    raw_chars = 0
    tokens_before = 0

    for msg in messages:
        if not isinstance(msg, dict):
            dropped_events += 1
            continue
        sender = str(msg.get("sender") or "").lower()
        role = "user" if sender in {"human", "user"} else "assistant" if sender == "assistant" else "system"

        text, t_stripped, think_stripped, msg_raw_chars = _extract_claude_message(msg)
        tool_blocks_stripped += t_stripped
        if think_stripped:
            thinking_blocks_stripped += 1
        raw_chars += msg_raw_chars
        tokens_before += estimate_tokens(text) + (msg_raw_chars - len(text)) // 4

        if role not in {"user", "assistant"} or not text:
            dropped_events += 1
            continue

        if role == "user":
            for anchor in extract_node_anchors(text):
                key = (anchor.tree_id, anchor.node_id)
                if key not in seen_anchors:
                    seen_anchors.add(key)
                    anchors.append(anchor)

        attached_files = [
            str(f.get("file_name"))
            for f in (msg.get("files") or [])
            if isinstance(f, dict) and f.get("file_name")
        ]

        turns.append(
            Turn(
                id=str(msg.get("uuid") or f"msg_{len(turns)}"),
                index=len(turns),
                role=role,
                text=text,
                timestamp=msg.get("created_at"),
                tool_calls_stripped=t_stripped,
                thinking_stripped=think_stripped,
                raw_chars=max(msg_raw_chars, len(text)),
                retained_chars=len(text),
                metadata={"files": attached_files} if attached_files else {},
            )
        )

    conv = Conversation(
        id=conv_id,
        title=title,
        source_tool=SourceTool.CLAUDE,
        turns=turns,
        created_at=raw.get("created_at"),
        updated_at=raw.get("updated_at"),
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
        metadata={"summary": raw.get("summary")} if raw.get("summary") else {},
    )
    if filter_noise:
        conv = apply_noise_filter(conv, noise_config)
    return conv


def parse_claude_export(
    data: list[dict[str, Any]] | dict[str, Any],
    *,
    source_path: str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> list[Conversation]:
    """Parse a Claude `conversations.json` export into normalized Conversations."""
    items = [data] if isinstance(data, dict) else list(data)
    return [
        _parse_single_claude_conversation(
            item,
            source_path=source_path,
            filter_noise=filter_noise,
            noise_config=noise_config,
        )
        for item in items
        if isinstance(item, dict) and "chat_messages" in item
    ]


def parse_claude_file(
    path: str | Path,
    *,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> list[Conversation]:
    p = Path(path)
    raw = json.loads(p.read_text(encoding="utf-8"))
    return parse_claude_export(
        raw,
        source_path=str(p),
        filter_noise=filter_noise,
        noise_config=noise_config,
    )
