"""Stateless parser for Claude Code `~/.claude/projects/<project>/*.jsonl` logs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from alder.models import SourceTool
from alder.parsers.base import Conversation, NoiseReport, Turn
from alder.parsers.noise_filter import NoiseFilterConfig, apply_noise_filter
from alder.schema import NodeAnchor, estimate_tokens, extract_node_anchors


def _order_dag_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order JSONL events respecting parentUuid links when present, preserving file order as tiebreaker."""
    by_uuid: dict[str, dict[str, Any]] = {}
    children: dict[str | None, list[dict[str, Any]]] = {}
    detached: list[dict[str, Any]] = []

    for ev in events:
        uid = ev.get("uuid")
        if isinstance(uid, str) and uid:
            by_uuid[uid] = ev

    if not by_uuid:
        return events

    for ev in events:
        uid = ev.get("uuid")
        parent = ev.get("parentUuid")
        if not uid:
            detached.append(ev)
        elif parent in by_uuid:
            children.setdefault(parent, []).append(ev)
        else:
            children.setdefault(None, []).append(ev)

    ordered: list[dict[str, Any]] = []
    visited: set[str] = set()

    def _visit(ev: dict[str, Any]) -> None:
        uid = ev.get("uuid")
        if isinstance(uid, str):
            if uid in visited:
                return
            visited.add(uid)
        ordered.append(ev)
        if isinstance(uid, str):
            for child in children.get(uid, []):
                _visit(child)

    for root in children.get(None, []):
        _visit(root)
    for ev in events:
        uid = ev.get("uuid")
        if isinstance(uid, str) and uid not in visited:
            _visit(ev)
    ordered.extend(detached)
    return ordered


def parse_claude_code_jsonl(
    lines: list[str],
    *,
    source_path: str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    """Parse a Claude Code session JSONL transcript with tool-call noise stripping."""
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

    ordered = _order_dag_events(events)

    session_id = "claude_code_session"
    cwd: str | None = None
    git_branch: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    turns: list[Turn] = []
    anchors: list[NodeAnchor] = []
    seen_anchors: set[tuple[str | None, str]] = set()

    dropped_events = 0
    tool_blocks_stripped = 0
    thinking_blocks_stripped = 0
    tokens_before = 0

    for ev in ordered:
        if ev.get("sessionId") and session_id == "claude_code_session":
            session_id = str(ev["sessionId"])
        if ev.get("cwd") and not cwd:
            cwd = str(ev["cwd"])
        if ev.get("gitBranch") and not git_branch:
            git_branch = str(ev["gitBranch"])
        ts = ev.get("timestamp")
        if isinstance(ts, str):
            if created_at is None:
                created_at = ts
            updated_at = ts

        ev_type = str(ev.get("type") or "")
        if ev_type not in {"user", "assistant"}:
            dropped_events += 1
            tokens_before += estimate_tokens(json.dumps(ev, ensure_ascii=False))
            continue

        msg = ev.get("message") or {}
        content = msg.get("content")
        ev_raw_chars = len(json.dumps(msg, ensure_ascii=False))
        tokens_before += estimate_tokens(json.dumps(msg, ensure_ascii=False))

        text_parts: list[str] = []
        t_stripped = 0
        think_stripped = False

        if isinstance(content, str):
            if content.strip():
                text_parts.append(content.strip())
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, str):
                    if block.strip():
                        text_parts.append(block.strip())
                    continue
                if not isinstance(block, dict):
                    continue
                btype = str(block.get("type") or "")
                if btype == "text":
                    t = str(block.get("text") or "").strip()
                    if t:
                        text_parts.append(t)
                elif btype == "thinking":
                    think_stripped = True
                    thinking_blocks_stripped += 1
                elif btype in {"tool_use", "tool_result"}:
                    t_stripped += 1
                    tool_blocks_stripped += 1

        # Legacy helper key when tool result is stored out-of-band
        if ev.get("toolUseResult") is not None and not text_parts:
            tool_blocks_stripped += 1
            dropped_events += 1
            continue

        joined = "\n\n".join(text_parts).strip()
        if not joined:
            dropped_events += 1
            continue

        if ev_type == "user":
            for anchor in extract_node_anchors(joined):
                key = (anchor.tree_id, anchor.node_id)
                if key not in seen_anchors:
                    seen_anchors.add(key)
                    anchors.append(anchor)

        turns.append(
            Turn(
                id=str(ev.get("uuid") or f"cc_{len(turns)}"),
                index=len(turns),
                role=ev_type,
                text=joined,
                timestamp=ts if isinstance(ts, str) else None,
                model=msg.get("model"),
                tool_calls_stripped=t_stripped,
                thinking_stripped=think_stripped,
                raw_chars=ev_raw_chars,
                retained_chars=len(joined),
            )
        )

    first_user = next((t.text for t in turns if t.role == "user"), "")
    title_seed = first_user.splitlines()[0][:80].strip() if first_user else ""
    title = title_seed or (f"Claude Code ({Path(cwd).name})" if cwd else f"Claude Code {session_id[:8]}")

    conv = Conversation(
        id=session_id,
        title=title,
        source_tool=SourceTool.CLAUDE_CODE,
        turns=turns,
        created_at=created_at,
        updated_at=updated_at,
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
        metadata={"cwd": cwd, "git_branch": git_branch},
    )
    if filter_noise:
        conv = apply_noise_filter(conv, noise_config)
    return conv


def parse_claude_code_file(
    path: str | Path,
    *,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines()
    return parse_claude_code_jsonl(
        lines,
        source_path=str(p),
        filter_noise=filter_noise,
        noise_config=noise_config,
    )
