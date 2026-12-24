"""Stateless parser for Antigravity `~/.gemini/antigravity/brain/<uuid>/.system_generated/logs/transcript.jsonl`.

Strictly reads `transcript.jsonl` (identical mental model to Claude Code and Codex CLI),
with surgical single-line fallback to sibling `transcript_full.jsonl` ONLY when a
retained visible turn has `"content"` in `truncated_fields`.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from alder.models import SourceTool
from alder.parsers.base import (
    Conversation,
    NoiseReport,
    Turn,
    collect_anchors,
    derive_readable_title,
    iter_jsonl_objects,
)
from alder.parsers.noise_filter import NoiseFilterConfig, apply_noise_filter
from alder.schema import estimate_tokens

_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_STRIP_META_BLOCKS_RE = re.compile(
    r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>.*?</(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>",
    re.DOTALL,
)
_BRAIN_UUID_RE = re.compile(r"/brain/([A-Za-z0-9._-]+)/")
_WORKSPACE_HINT_RE = re.compile(r"/(?:Projects|projects|workspace|repos|src)/(?:[^/\s]+/)?([A-Za-z0-9._-]+)")


def _clean_user_input(raw: str) -> tuple[str, bool]:
    """Extract clean user prompt text and return (text, has_user_request_tag)."""
    text = (raw or "").strip()
    m = _USER_REQUEST_RE.search(text)
    if m:
        inner = m.group(1).strip()
        # Preserve preceding artifact comments if <USER_REQUEST> body itself is empty
        if inner:
            return inner, True
        without_meta = _STRIP_META_BLOCKS_RE.sub("", text)
        without_req = _USER_REQUEST_RE.sub("", without_meta).strip()
        return without_req, True

    cleaned = _STRIP_META_BLOCKS_RE.sub("", text).strip()
    return cleaned, False


def _load_full_contents_for_steps(
    full_path: Path,
    needed_steps: set[int],
) -> dict[int, str]:
    """Stream `transcript_full.jsonl` line-by-line to hydrate only truncated visible turns."""
    if not needed_steps or not full_path.is_file():
        return {}
    hydrated: dict[int, str] = {}
    try:
        with full_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if len(hydrated) >= len(needed_steps):
                    break
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    obj = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                step_idx = obj.get("step_index")
                if isinstance(step_idx, int) and step_idx in needed_steps:
                    content = obj.get("content")
                    if isinstance(content, str) and content.strip():
                        hydrated[step_idx] = content
    except OSError:
        return {}
    return hydrated


def _infer_conversation_id(source_path: str | None, events: list[dict[str, Any]]) -> str:
    if source_path:
        normalized = source_path.replace("\\", "/")
        m = _BRAIN_UUID_RE.search(normalized)
        if m:
            return m.group(1)
        stem = Path(source_path).stem
        if stem not in {"transcript", "transcript_full"}:
            return stem
    seed = json.dumps(events[:2], ensure_ascii=False) if events else "antigravity"
    return f"agy_{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:12]}"


def parse_antigravity_jsonl(
    lines: list[str],
    *,
    full_transcript_path: str | Path | None = None,
    source_path: str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    """Parse an Antigravity `transcript.jsonl` file while stripping mechanical tool noise."""
    events, raw_chars = iter_jsonl_objects(lines)

    # Identify any retained visible turns whose `content` was truncated
    needed_full_steps: set[int] = set()
    for ev in events:
        src = str(ev.get("source") or "")
        etype = str(ev.get("type") or "")
        is_visible = (
            (src == "USER_EXPLICIT" and etype == "USER_INPUT")
            or (src == "MODEL" and etype == "PLANNER_RESPONSE" and isinstance(ev.get("content"), str) and ev["content"].strip())
        )
        if is_visible and "content" in (ev.get("truncated_fields") or []):
            step_idx = ev.get("step_index")
            if isinstance(step_idx, int):
                needed_full_steps.add(step_idx)

    resolved_full_path: Path | None = None
    if full_transcript_path:
        resolved_full_path = Path(full_transcript_path)
    elif source_path and Path(source_path).name == "transcript.jsonl":
        sibling = Path(source_path).with_name("transcript_full.jsonl")
        if sibling.is_file():
            resolved_full_path = sibling

    hydrated_map = (
        _load_full_contents_for_steps(resolved_full_path, needed_full_steps)
        if resolved_full_path is not None
        else {}
    )

    turns: list[Turn] = []
    created_at: str | None = None
    updated_at: str | None = None
    first_user_has_tag: bool | None = None

    dropped_events = 0
    tool_blocks_stripped = 0
    thinking_blocks_stripped = 0
    tokens_before = 0

    for idx, ev in enumerate(events):
        ts = ev.get("created_at")
        if isinstance(ts, str):
            if created_at is None:
                created_at = ts
            updated_at = ts

        ev_json = json.dumps(ev, ensure_ascii=False)
        tokens_before += estimate_tokens(ev_json)

        src = str(ev.get("source") or "")
        etype = str(ev.get("type") or "")
        step_idx = ev.get("step_index")
        step_id = f"step_{step_idx}" if isinstance(step_idx, int) else f"agy_{idx}"

        if src == "USER_EXPLICIT" and etype == "USER_INPUT":
            raw_content = hydrated_map.get(step_idx) if isinstance(step_idx, int) else None
            if raw_content is None:
                raw_content = str(ev.get("content") or "")
            cleaned, has_tag = _clean_user_input(raw_content)
            if first_user_has_tag is None:
                first_user_has_tag = has_tag
            if not cleaned:
                dropped_events += 1
                continue
            turns.append(
                Turn(
                    id=step_id,
                    index=len(turns),
                    role="user",
                    text=cleaned,
                    timestamp=ts if isinstance(ts, str) else None,
                    raw_chars=len(ev_json),
                    retained_chars=len(cleaned),
                )
            )
            continue

        if src == "MODEL" and etype == "PLANNER_RESPONSE":
            tool_calls = ev.get("tool_calls")
            t_count = len(tool_calls) if isinstance(tool_calls, list) else 0
            tool_blocks_stripped += t_count
            has_thinking = bool(ev.get("thinking"))
            if has_thinking:
                thinking_blocks_stripped += 1

            raw_content = hydrated_map.get(step_idx) if isinstance(step_idx, int) else None
            if raw_content is None:
                raw_content = ev.get("content")
            visible_text = str(raw_content).strip() if isinstance(raw_content, str) else ""
            if not visible_text:
                dropped_events += 1
                continue

            turns.append(
                Turn(
                    id=step_id,
                    index=len(turns),
                    role="assistant",
                    text=visible_text,
                    timestamp=ts if isinstance(ts, str) else None,
                    model=ev.get("model"),
                    tool_calls_stripped=t_count,
                    thinking_stripped=has_thinking,
                    raw_chars=len(ev_json),
                    retained_chars=len(visible_text),
                )
            )
            continue

        # GENERIC tool outputs and SYSTEM_MESSAGE events are mechanical noise
        if etype == "GENERIC":
            tool_blocks_stripped += 1
        dropped_events += 1

    conv_id = _infer_conversation_id(source_path, events)
    title = derive_readable_title(turns, fallback=f"Antigravity {conv_id[:8]}")
    # Real Antigravity subagents either start with SYSTEM_MESSAGE (zero USER_INPUT)
    # or have a USER_INPUT without <USER_REQUEST>. Top-level user sessions always carry <USER_REQUEST>.
    is_subagent = first_user_has_tag is not True

    inferred_project: str | None = None
    first_user_text = next((t.text for t in turns if t.role == "user"), "")
    m_proj = _WORKSPACE_HINT_RE.search(first_user_text)
    if m_proj:
        inferred_project = m_proj.group(1)

    conv = Conversation(
        id=conv_id,
        title=title,
        source_tool=SourceTool.ANTIGRAVITY,
        turns=turns,
        created_at=created_at,
        updated_at=updated_at,
        source_path=source_path,
        anchors=collect_anchors(t.text for t in turns if t.role == "user"),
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
        metadata={"is_subagent": is_subagent, "cwd": inferred_project},
    )
    if filter_noise:
        conv = apply_noise_filter(conv, noise_config)
    return conv


def parse_antigravity_file(
    path: str | Path,
    *,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    p = Path(path)
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    return parse_antigravity_jsonl(
        lines,
        source_path=str(p),
        filter_noise=filter_noise,
        noise_config=noise_config,
    )
