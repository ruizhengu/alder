"""Unified stateless ingestion entrypoints with automatic source format detection."""

from __future__ import annotations

import json
from pathlib import Path

from alder.models import SourceTool
from alder.parsers.base import Conversation, NoiseReport, Turn
from alder.parsers.chatgpt import parse_chatgpt_export, parse_chatgpt_file
from alder.parsers.claude import parse_claude_export, parse_claude_file
from alder.parsers.claude_code import parse_claude_code_file, parse_claude_code_jsonl
from alder.parsers.codex import parse_codex_file, parse_codex_jsonl
from alder.parsers.cursor import parse_cursor_file, parse_cursor_jsonl
from alder.parsers.markdown_paste import parse_markdown_file, parse_markdown_paste
from alder.parsers.noise_filter import NoiseFilterConfig, apply_noise_filter, filter_turn_text


def detect_file_source(path: str | Path) -> SourceTool:
    """Heuristically detect the SourceTool of a local export or transcript file."""
    p = Path(path)
    suffix = p.suffix.lower()

    if suffix in {".vscdb", ".sqlite", ".sqlite3", ".db"} or p.name == "state.vscdb":
        raise ValueError(
            "Cursor state.vscdb parsing is prohibited in Alder v0.1 to prevent SQLITE_BUSY/corruption. "
            "Pass ~/.cursor/projects/<slug>/agent-transcripts/**/<uuid>.jsonl instead."
        )

    if suffix in {".md", ".markdown", ".txt"}:
        content = p.read_text(encoding="utf-8", errors="replace")[:4000]
        if "perplexity.ai" in content.lower() or "sources:" in content.lower():
            return SourceTool.PERPLEXITY
        return SourceTool.MARKDOWN

    if suffix == ".json":
        raw = json.loads(p.read_text(encoding="utf-8"))
        sample = raw[0] if isinstance(raw, list) and raw else raw
        if isinstance(sample, dict):
            if "mapping" in sample:
                return SourceTool.CHATGPT
            if "chat_messages" in sample:
                return SourceTool.CLAUDE
        return SourceTool.UNKNOWN

    if suffix == ".jsonl":
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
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
            if ev_type in {"session_meta", "turn_context", "event_msg", "response_item", "token_usage_record"}:
                return SourceTool.CODEX
            if "parentUuid" in obj or "sessionId" in obj or ev_type in {"user", "assistant", "progress", "system"}:
                return SourceTool.CLAUDE_CODE
            if "role" in obj and "message" in obj:
                return SourceTool.CURSOR
        return SourceTool.UNKNOWN

    return SourceTool.UNKNOWN


def parse_file(
    path: str | Path,
    *,
    source: SourceTool | str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> list[Conversation]:
    """Parse any supported v0.1 transcript or export file into normalized Conversations."""
    p = Path(path)
    resolved = SourceTool.coerce(source) if isinstance(source, str) else (source or detect_file_source(p))

    if resolved == SourceTool.CHATGPT:
        return parse_chatgpt_file(p, filter_noise=filter_noise, noise_config=noise_config)
    if resolved == SourceTool.CLAUDE:
        return parse_claude_file(p, filter_noise=filter_noise, noise_config=noise_config)
    if resolved == SourceTool.CLAUDE_CODE:
        return [parse_claude_code_file(p, filter_noise=filter_noise, noise_config=noise_config)]
    if resolved == SourceTool.CODEX:
        return [parse_codex_file(p, filter_noise=filter_noise, noise_config=noise_config)]
    if resolved == SourceTool.CURSOR:
        return [parse_cursor_file(p, filter_noise=filter_noise, noise_config=noise_config)]
    if resolved in {SourceTool.PERPLEXITY, SourceTool.MARKDOWN}:
        return [
            parse_markdown_file(
                p,
                source_tool=resolved,
                filter_noise=filter_noise,
                noise_config=noise_config,
            )
        ]

    raise ValueError(f"Unsupported or unrecognized transcript format for '{p}'")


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
    "detect_file_source",
    "filter_turn_text",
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
]
