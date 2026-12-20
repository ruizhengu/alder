"""Stateless parser for Cursor `~/.cursor/projects/*/agent-transcripts/*.jsonl`.

Guardrail (v0.1): Explicitly prohibits reading live `state.vscdb` SQLite files
to avoid `SQLITE_BUSY` locks or database corruption on multi-GB workspaces.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from alder.models import SourceTool
from alder.parsers.base import Conversation, NoiseReport, Turn, unix_to_iso
from alder.parsers.noise_filter import NoiseFilterConfig, apply_noise_filter
from alder.schema import NodeAnchor, estimate_tokens, extract_node_anchors


def parse_cursor_jsonl(
    lines: list[str],
    *,
    session_id: str | None = None,
    fallback_timestamp: str | None = None,
    source_path: str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    """Parse a Cursor Composer 2+ agent-transcript JSONL file."""
    events: list[dict[str, Any]] = []
    raw_chars = 0
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        raw_chars += len(stripped)
        try:
            obj = json.loads(stripped)
            if isinstance(obj, dict):
                events.append(obj)
        except json.JSONDecodeError:
            continue

    turns: list[Turn] = []
    anchors: list[NodeAnchor] = []
    seen_anchors: set[tuple[str | None, str]] = set()

    dropped_events = 0
    tool_blocks_stripped = 0
    thinking_blocks_stripped = 0
    tokens_before = 0

    for idx, ev in enumerate(events):
        role = str(ev.get("role") or "").lower()
        msg = ev.get("message") or {}
        if not isinstance(msg, dict):
            msg = {}
        content = msg.get("content")
        ev_json = json.dumps(ev, ensure_ascii=False)
        tokens_before += estimate_tokens(ev_json)

        if role not in {"user", "assistant"}:
            dropped_events += 1
            continue

        text_parts: list[str] = []
        t_stripped = 0
        think_stripped = False

        if isinstance(content, str):
            if content.strip():
                text_parts.append(content.strip())
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, str) and block.strip():
                    text_parts.append(block.strip())
                elif isinstance(block, dict):
                    btype = str(block.get("type") or "")
                    if btype == "text":
                        t = str(block.get("text") or "").strip()
                        if t:
                            text_parts.append(t)
                    elif btype in {"tool_use", "tool_result"}:
                        t_stripped += 1
                        tool_blocks_stripped += 1
                    elif btype == "thinking":
                        think_stripped = True
                        thinking_blocks_stripped += 1

        joined = "\n\n".join(text_parts).strip()
        if not joined:
            dropped_events += 1
            continue

        if role == "user":
            for anchor in extract_node_anchors(joined):
                key = (anchor.tree_id, anchor.node_id)
                if key not in seen_anchors:
                    seen_anchors.add(key)
                    anchors.append(anchor)

        ts = ev.get("timestamp") if isinstance(ev.get("timestamp"), str) else fallback_timestamp
        turns.append(
            Turn(
                id=str(ev.get("id") or f"cursor_{idx}"),
                index=len(turns),
                role=role,
                text=joined,
                timestamp=ts,
                tool_calls_stripped=t_stripped,
                thinking_stripped=think_stripped,
                raw_chars=len(ev_json),
                retained_chars=len(joined),
            )
        )

    conv_id = session_id or (Path(source_path).stem if source_path else "cursor_session")
    first_user = next((t.text for t in turns if t.role == "user"), "")
    title = (first_user.splitlines()[0][:80].strip() if first_user else "") or f"Cursor {conv_id[:8]}"

    conv = Conversation(
        id=conv_id,
        title=title,
        source_tool=SourceTool.CURSOR,
        turns=turns,
        created_at=fallback_timestamp,
        updated_at=fallback_timestamp,
        source_path=source_path,
        anchors=anchors,
        noise_report=NoiseReport(
            raw_events=len(events),
            retained_turns=len(turns),
            dropped_events=dropped_events,
            tool_blocks_stripped=tool_blocks_stripped,
            thinking_blocks_stripped=thinking_blocks_stripped,
            raw_chars=raw_chars,
            retained_chars=sum(len(t.text) for t in turns),
            estimated_tokens_before=tokens_before,
            estimated_tokens_after=sum(estimate_tokens(t.text) for t in turns),
        ),
    )
    if filter_noise:
        conv = apply_noise_filter(conv, noise_config)
    return conv


def parse_cursor_file(
    path: str | Path,
    *,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    p = Path(path)
    if p.suffix.lower() in {".vscdb", ".sqlite", ".sqlite3", ".db"} or p.name == "state.vscdb":
        raise ValueError(
            "Cursor state.vscdb parsing is prohibited in Alder v0.1 to prevent SQLITE_BUSY/corruption. "
            "Pass ~/.cursor/projects/<slug>/agent-transcripts/**/<uuid>.jsonl instead."
        )
    fallback_ts = unix_to_iso(p.stat().st_mtime) if p.exists() else None
    lines = p.read_text(encoding="utf-8").splitlines()
    return parse_cursor_jsonl(
        lines,
        session_id=p.stem,
        fallback_timestamp=fallback_ts,
        source_path=str(p),
        filter_noise=filter_noise,
        noise_config=noise_config,
    )
