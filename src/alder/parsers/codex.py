"""Stateless parser for OpenAI Codex CLI `~/.codex/sessions/**/rollout-*.jsonl` logs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from alder.models import SourceTool
from alder.parsers.base import Conversation, NoiseReport, Turn
from alder.parsers.noise_filter import NoiseFilterConfig, apply_noise_filter
from alder.schema import NodeAnchor, estimate_tokens, extract_node_anchors


def _extract_codex_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict):
                itype = str(item.get("type") or "")
                if itype in {"input_text", "output_text", "text", ""}:
                    txt = str(item.get("text") or "").strip()
                    if txt:
                        parts.append(txt)
        return "\n".join(parts).strip()
    return ""


def parse_codex_jsonl(
    lines: list[str],
    *,
    source_path: str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    """Parse a Codex CLI rollout JSONL session with tool/reasoning noise filtering."""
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

    session_id = "codex_session"
    cwd: str | None = None
    cli_version: str | None = None
    model_provider: str | None = None
    active_model: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    turns: list[Turn] = []
    anchors: list[NodeAnchor] = []
    seen_anchors: set[tuple[str | None, str]] = set()

    dropped_events = 0
    tool_blocks_stripped = 0
    thinking_blocks_stripped = 0
    tokens_before = 0

    for idx, ev in enumerate(events):
        ts = ev.get("timestamp")
        if isinstance(ts, str):
            if created_at is None:
                created_at = ts
            updated_at = ts

        ev_type = str(ev.get("type") or "")
        payload = ev.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}

        ev_json = json.dumps(payload, ensure_ascii=False)
        tokens_before += estimate_tokens(ev_json)

        if ev_type == "session_meta":
            session_id = str(payload.get("session_id") or payload.get("id") or session_id)
            cwd = payload.get("cwd") or cwd
            cli_version = payload.get("cli_version") or cli_version
            model_provider = payload.get("model_provider") or model_provider
            dropped_events += 1
            continue

        if ev_type == "turn_context":
            if payload.get("model"):
                active_model = str(payload["model"])
            dropped_events += 1
            continue

        if ev_type == "token_usage_record":
            dropped_events += 1
            continue

        if ev_type == "event_msg":
            ptype = str(payload.get("type") or "")
            if ptype in {"user_message", "user_prompt"}:
                text = str(payload.get("message") or payload.get("text") or "").strip()
                if not text:
                    dropped_events += 1
                    continue
                for anchor in extract_node_anchors(text):
                    key = (anchor.tree_id, anchor.node_id)
                    if key not in seen_anchors:
                        seen_anchors.add(key)
                        anchors.append(anchor)
                turns.append(
                    Turn(
                        id=f"codex_ev_{idx}",
                        index=len(turns),
                        role="user",
                        text=text,
                        timestamp=ts if isinstance(ts, str) else None,
                        model=active_model,
                        raw_chars=len(ev_json),
                        retained_chars=len(text),
                    )
                )
            elif ptype == "agent_message":
                text = str(payload.get("message") or payload.get("text") or "").strip()
                if text:
                    turns.append(
                        Turn(
                            id=f"codex_ev_{idx}",
                            index=len(turns),
                            role="assistant",
                            text=text,
                            timestamp=ts if isinstance(ts, str) else None,
                            model=active_model,
                            raw_chars=len(ev_json),
                            retained_chars=len(text),
                        )
                    )
                else:
                    dropped_events += 1
            else:
                # task_started, task_complete, token_count, item_completed, etc.
                dropped_events += 1
            continue

        if ev_type == "response_item":
            ptype = str(payload.get("type") or "")
            if ptype == "reasoning":
                thinking_blocks_stripped += 1
                dropped_events += 1
                continue
            if ptype in {
                "function_call",
                "custom_tool_call",
                "function_call_output",
                "custom_tool_call_output",
                "local_shell_call",
            }:
                tool_blocks_stripped += 1
                dropped_events += 1
                continue
            if ptype == "message":
                role = str(payload.get("role") or "assistant")
                if role not in {"user", "assistant"}:
                    dropped_events += 1
                    continue
                text = _extract_codex_content(payload.get("content"))
                if not text:
                    dropped_events += 1
                    continue
                # Deduplicate if event_msg already emitted identical adjacent user/assistant text
                if turns and turns[-1].role == role and turns[-1].text == text:
                    dropped_events += 1
                    continue
                if role == "user":
                    for anchor in extract_node_anchors(text):
                        key = (anchor.tree_id, anchor.node_id)
                        if key not in seen_anchors:
                            seen_anchors.add(key)
                            anchors.append(anchor)
                turns.append(
                    Turn(
                        id=str(payload.get("id") or f"codex_ri_{idx}"),
                        index=len(turns),
                        role=role,
                        text=text,
                        timestamp=ts if isinstance(ts, str) else None,
                        model=active_model,
                        raw_chars=len(ev_json),
                        retained_chars=len(text),
                    )
                )
                continue

        dropped_events += 1

    first_user = next((t.text for t in turns if t.role == "user"), "")
    title_seed = first_user.splitlines()[0][:80].strip() if first_user else ""
    title = title_seed or (f"Codex ({Path(cwd).name})" if cwd else f"Codex {session_id[:8]}")

    conv = Conversation(
        id=session_id,
        title=title,
        source_tool=SourceTool.CODEX,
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
        metadata={
            "cwd": cwd,
            "cli_version": cli_version,
            "model_provider": model_provider,
        },
    )
    if filter_noise:
        conv = apply_noise_filter(conv, noise_config)
    return conv


def parse_codex_file(
    path: str | Path,
    *,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines()
    return parse_codex_jsonl(
        lines,
        source_path=str(p),
        filter_noise=filter_noise,
        noise_config=noise_config,
    )
