"""Unified stateless ingestion entrypoints with automatic source format detection.

Single authoritative seam (`detect_text_source` / `parse_text` / `parse_file`)
shared by the `alder` CLI and downstream callers such as `alder-core`.
"""

from __future__ import annotations

import json
from pathlib import Path

from alder.models import SourceTool
from alder.parsers.antigravity import parse_antigravity_file, parse_antigravity_jsonl
from alder.parsers.base import Conversation, NoiseReport, Turn, unix_to_iso
from alder.parsers.chatgpt import parse_chatgpt_export, parse_chatgpt_file
from alder.parsers.claude import parse_claude_export, parse_claude_file
from alder.parsers.claude_code import parse_claude_code_file, parse_claude_code_jsonl
from alder.parsers.codex import parse_codex_file, parse_codex_jsonl
from alder.parsers.cursor import parse_cursor_file, parse_cursor_jsonl
from alder.parsers.markdown_paste import parse_markdown_file, parse_markdown_paste
from alder.parsers.noise_filter import NoiseFilterConfig, apply_noise_filter, filter_turn_text

_FORBIDDEN_DB_SUFFIXES = {".vscdb", ".sqlite", ".sqlite3", ".db"}
_CODEX_EVENT_TYPES = {
    "session_meta",
    "turn_context",
    "event_msg",
    "response_item",
    "token_usage_record",
}
_ANTIGRAVITY_EVENT_TYPES = {
    "USER_INPUT",
    "PLANNER_RESPONSE",
    "GENERIC",
    "SYSTEM_MESSAGE",
}


def assert_safe_source_filename(filename: str | Path | None) -> None:
    """Enforce v0.1 guardrail: unconditionally reject Cursor state.vscdb / live SQLite files."""
    if not filename:
        return
    p = Path(filename)
    if p.suffix.lower() in _FORBIDDEN_DB_SUFFIXES or p.name.lower() == "state.vscdb":
        raise ValueError(
            "Cursor state.vscdb parsing is prohibited in Alder v0.1 to prevent SQLITE_BUSY/corruption. "
            "Pass ~/.cursor/projects/<slug>/agent-transcripts/**/<uuid>.jsonl instead."
        )


def detect_text_source(text: str, *, filename: str | Path | None = None) -> SourceTool:
    """Detect SourceTool from raw text content and optional filename hint."""
    assert_safe_source_filename(filename)

    stripped = (text or "").strip()
    if not stripped:
        return SourceTool.UNKNOWN

    suffix = Path(filename).suffix.lower() if filename else ""

    # 1. Explicit Markdown/text extension
    if suffix in {".md", ".markdown", ".txt"}:
        head = stripped[:4000].lower()
        return SourceTool.PERPLEXITY if ("perplexity.ai" in head or "sources:" in head) else SourceTool.MARKDOWN

    # 2. Full-document JSON (ChatGPT or Claude conversations.json — list or single object)
    if suffix == ".json" or stripped[0] in "[{":
        try:
            raw = json.loads(stripped)
            sample = raw[0] if isinstance(raw, list) and raw else raw
            if isinstance(sample, dict):
                if "mapping" in sample:
                    return SourceTool.CHATGPT
                if "chat_messages" in sample:
                    return SourceTool.CLAUDE
        except json.JSONDecodeError:
            pass
        if suffix == ".json":
            return SourceTool.UNKNOWN

    # 3. Line-delimited JSONL (Codex, Claude Code, Cursor)
    if suffix == ".jsonl" or stripped.startswith("{"):
        for line in stripped.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            ev_type = obj.get("type")
            if ev_type in _ANTIGRAVITY_EVENT_TYPES and "step_index" in obj and "source" in obj:
                return SourceTool.ANTIGRAVITY
            if ev_type in _CODEX_EVENT_TYPES:
                return SourceTool.CODEX
            if "parentUuid" in obj or "sessionId" in obj or ev_type in {"user", "assistant", "progress", "system"}:
                return SourceTool.CLAUDE_CODE
            if "role" in obj and "message" in obj:
                return SourceTool.CURSOR
        if suffix == ".jsonl":
            return SourceTool.UNKNOWN

    # 4. Fallback to pasted Perplexity / Markdown text
    head = stripped[:4000].lower()
    if "perplexity.ai" in head or "sources:" in head:
        return SourceTool.PERPLEXITY
    return SourceTool.MARKDOWN


def detect_file_source(path: str | Path) -> SourceTool:
    """Detect the SourceTool of a local export or transcript file."""
    p = Path(path)
    assert_safe_source_filename(p)
    return detect_text_source(p.read_text(encoding="utf-8", errors="replace"), filename=p)


def parse_text(
    text: str,
    *,
    filename: str | Path | None = None,
    source: SourceTool | str | None = None,
    source_path: str | None = None,
    fallback_timestamp: str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> list[Conversation]:
    """Parse raw text/JSON/JSONL into normalized Conversations through one authoritative seam."""
    assert_safe_source_filename(filename or source_path)

    stripped = (text or "").strip()
    if not stripped:
        raise ValueError("Input conversation content is empty")

    if source is None or (isinstance(source, str) and source.strip().lower() in {"", "auto"}):
        resolved = detect_text_source(stripped, filename=filename)
    elif isinstance(source, str):
        resolved = SourceTool.coerce(source)
    else:
        resolved = source

    path_str = source_path or (str(filename) if filename else None)

    if resolved == SourceTool.CHATGPT:
        return parse_chatgpt_export(
            json.loads(stripped),
            source_path=path_str,
            filter_noise=filter_noise,
            noise_config=noise_config,
        )
    if resolved == SourceTool.CLAUDE:
        return parse_claude_export(
            json.loads(stripped),
            source_path=path_str,
            filter_noise=filter_noise,
            noise_config=noise_config,
        )
    if resolved == SourceTool.CLAUDE_CODE:
        return [
            parse_claude_code_jsonl(
                stripped.splitlines(),
                source_path=path_str,
                filter_noise=filter_noise,
                noise_config=noise_config,
            )
        ]
    if resolved == SourceTool.CODEX:
        return [
            parse_codex_jsonl(
                stripped.splitlines(),
                source_path=path_str,
                filter_noise=filter_noise,
                noise_config=noise_config,
            )
        ]
    if resolved == SourceTool.CURSOR:
        session_id = Path(filename).stem if filename else None
        return [
            parse_cursor_jsonl(
                stripped.splitlines(),
                session_id=session_id,
                fallback_timestamp=fallback_timestamp,
                source_path=path_str,
                filter_noise=filter_noise,
                noise_config=noise_config,
            )
        ]
    if resolved == SourceTool.ANTIGRAVITY:
        return [
            parse_antigravity_jsonl(
                stripped.splitlines(),
                source_path=path_str,
                filter_noise=filter_noise,
                noise_config=noise_config,
            )
        ]
    if resolved in {SourceTool.PERPLEXITY, SourceTool.MARKDOWN}:
        return [
            parse_markdown_paste(
                stripped,
                source_tool=resolved,
                source_path=path_str,
                filter_noise=filter_noise,
                noise_config=noise_config,
            )
        ]

    raise ValueError(f"Unsupported or unrecognized transcript format for '{path_str or 'text'}'")


def parse_file(
    path: str | Path,
    *,
    source: SourceTool | str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> list[Conversation]:
    """Parse any supported v0.1 transcript or export file into normalized Conversations."""
    p = Path(path)
    assert_safe_source_filename(p)
    fallback_ts = unix_to_iso(p.stat().st_mtime) if p.exists() else None
    return parse_text(
        p.read_text(encoding="utf-8"),
        filename=p,
        source=source,
        source_path=str(p),
        fallback_timestamp=fallback_ts,
        filter_noise=filter_noise,
        noise_config=noise_config,
    )


def parse_directory(
    directory: str | Path,
    *,
    recursive: bool = True,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> list[Conversation]:
    """Parse all supported `.json`, `.jsonl`, `.md` files under a directory."""
    root = Path(directory)
    pattern = "**/*" if recursive else "*"
    conversations: list[Conversation] = []
    for candidate in sorted(root.glob(pattern)):
        if not candidate.is_file():
            continue
        if candidate.suffix.lower() not in {".json", ".jsonl", ".md", ".markdown"}:
            continue
        try:
            detected = detect_file_source(candidate)
            if detected == SourceTool.UNKNOWN:
                continue
            conversations.extend(
                parse_file(
                    candidate,
                    source=detected,
                    filter_noise=filter_noise,
                    noise_config=noise_config,
                )
            )
        except Exception:
            continue
    return conversations


__all__ = [
    "Conversation",
    "NoiseFilterConfig",
    "NoiseReport",
    "Turn",
    "apply_noise_filter",
    "assert_safe_source_filename",
    "detect_file_source",
    "detect_text_source",
    "filter_turn_text",
    "parse_antigravity_file",
    "parse_antigravity_jsonl",
    "parse_chatgpt_export",
    "parse_chatgpt_file",
    "parse_claude_code_file",
    "parse_claude_code_jsonl",
    "parse_claude_export",
    "parse_claude_file",
    "parse_codex_file",
    "parse_codex_jsonl",
    "parse_cursor_file",
    "parse_cursor_jsonl",
    "parse_directory",
    "parse_file",
    "parse_markdown_file",
    "parse_markdown_paste",
    "parse_text",
]
