"""Deterministic CLI tool-call and mechanical log noise filter.

Coding agent logs (Claude Code, Codex CLI, Cursor) are typically 75-95%
mechanical tool calls, diffs, and build output. This filter strips low-signal
mechanical chatter while preserving human questions, architectural rationales,
root-cause analyses, and distilled conclusions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from alder.parsers.base import Conversation, NoiseReport, Turn
from alder.schema import estimate_tokens

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_SYSTEM_WRAPPER_RE = re.compile(
    r"<(?:system-reminder|command-message|command-name|local-command-stdout|tool_result)[^>]*>.*?</(?:system-reminder|command-message|command-name|local-command-stdout|tool_result)>",
    re.DOTALL | re.IGNORECASE,
)
_DIFF_BLOCK_RE = re.compile(
    r"```(?:diff|patch)\n.*?```",
    re.DOTALL,
)
_RAW_GIT_DIFF_RE = re.compile(
    r"(?:^diff --git .*?(?:\n(?![A-Z#]).*)*)",
    re.MULTILINE,
)
_LARGE_CODE_OR_LOG_FENCE_RE = re.compile(
    r"```(?P<lang>[a-zA-Z0-9_-]*)\n(?P<body>.*?)```",
    re.DOTALL,
)

_MECHANICAL_ACK_PATTERNS = (
    re.compile(
        r"^(?:let me|i(?:'ll| will)(?:\s+now)?|i'm going to|now i(?:'ll| will))\s+"
        r"(?:read|check|inspect|look at|search|grep|open|view|run|execute|edit|update)\b[^.!?]{0,140}[.!]?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:reading|checking|inspecting|running|searching|editing)\s+[^\n]{0,120}\.{0,3}$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:我(?:先|来|马上)?(?:查看|检查|读取|运行|搜索|打开|修改))[^\n。！]{0,60}[。！]?$"
    ),
)

_HIGH_SIGNAL_KEYWORDS = (
    "because",
    "trade-off",
    "tradeoff",
    "decision",
    "decided",
    "conclusion",
    "root cause",
    "instead of",
    "architecture",
    "summary",
    "why ",
    "open question",
    "conclusion:",
    "决定",
    "结论",
    "原因",
    "权衡",
    "架构",
    "总结",
    "待确认",
)


@dataclass(slots=True)
class NoiseFilterConfig:
    strip_ansi: bool = True
    strip_system_wrappers: bool = True
    collapse_large_diffs: bool = True
    max_fence_chars: int = 900
    drop_mechanical_acks: bool = True
    min_retained_chars: int = 4


def _looks_like_log_dump(body: str) -> bool:
    lines = [ln for ln in body.splitlines() if ln.strip()]
    if len(lines) < 12:
        return False
    log_like = sum(
        1
        for ln in lines
        if re.match(
            r"^(?:\[?\d{4}-\d{2}-\d{2}|INFO|WARN|ERROR|DEBUG|PASS|FAIL|ok\s+|\s*at\s+|\+\s|-\s|\s*\d+\s*\|)",
            ln.strip(),
        )
    )
    return (log_like / len(lines)) >= 0.45


def _has_high_signal(text: str) -> bool:
    lower = text.lower()
    return any(kw in lower for kw in _HIGH_SIGNAL_KEYWORDS)


def filter_turn_text(
    text: str,
    *,
    role: str = "assistant",
    config: NoiseFilterConfig | None = None,
) -> tuple[str, list[str]]:
    """Clean mechanical noise from a single turn, returning (cleaned_text, noise_tags)."""
    cfg = config or NoiseFilterConfig()
    tags: list[str] = []
    cleaned = text or ""

    if cfg.strip_ansi and "\x1b[" in cleaned:
        cleaned = _ANSI_ESCAPE_RE.sub("", cleaned)
        tags.append("ansi_stripped")

    if cfg.strip_system_wrappers:
        after = _SYSTEM_WRAPPER_RE.sub("", cleaned)
        if after != cleaned:
            cleaned = after
            tags.append("system_wrapper_stripped")

    if cfg.collapse_large_diffs:
        def _replace_diff(match: re.Match[str]) -> str:
            block = match.group(0)
            if len(block) > 400:
                tags.append("large_diff_collapsed")
                return "[diff omitted by noise filter]"
            return block

        cleaned = _DIFF_BLOCK_RE.sub(_replace_diff, cleaned)
        if "diff --git " in cleaned and len(cleaned) > 600:
            cleaned = _RAW_GIT_DIFF_RE.sub("[git diff omitted by noise filter]", cleaned)
            tags.append("raw_git_diff_collapsed")

    if cfg.max_fence_chars > 0:
        def _shrink_fence(match: re.Match[str]) -> str:
            lang = match.group("lang")
            body = match.group("body")
            if len(body) > cfg.max_fence_chars and (
                _looks_like_log_dump(body) or lang.lower() in {"", "text", "txt", "log", "sh", "bash", "console", "diff"}
            ):
                tags.append("verbose_fence_trimmed")
                head = "\n".join(body.splitlines()[:6]).strip()
                return f"```{lang}\n{head}\n... [trimmed {len(body)} chars of verbose output]\n```"
            return match.group(0)

        cleaned = _LARGE_CODE_OR_LOG_FENCE_RE.sub(_shrink_fence, cleaned)

    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    if (
        cfg.drop_mechanical_acks
        and role == "assistant"
        and cleaned
        and not _has_high_signal(cleaned)
        and len(cleaned) <= 220
    ):
        for pat in _MECHANICAL_ACK_PATTERNS:
            if pat.match(cleaned):
                tags.append("mechanical_ack_dropped")
                return "", tags

    if len(cleaned) < cfg.min_retained_chars:
        if cleaned:
            tags.append("too_short_dropped")
        return "", tags

    return cleaned, tags


def apply_noise_filter(
    conversation: Conversation,
    config: NoiseFilterConfig | None = None,
) -> Conversation:
    """Apply the noise filter across a parsed Conversation and update NoiseReport."""
    cfg = config or NoiseFilterConfig()
    kept_turns: list[Turn] = []
    dropped_here = 0

    tokens_before = conversation.noise_report.estimated_tokens_before
    if tokens_before == 0:
        tokens_before = sum(estimate_tokens(t.text) for t in conversation.turns)

    raw_chars = conversation.noise_report.raw_chars
    if raw_chars == 0:
        raw_chars = sum(max(t.raw_chars, len(t.text)) for t in conversation.turns)

    for turn in conversation.turns:
        cleaned, tags = filter_turn_text(turn.text, role=turn.role, config=cfg)
        if not cleaned:
            dropped_here += 1
            continue
        new_turn = Turn(
            id=turn.id,
            index=len(kept_turns),
            role=turn.role,
            text=cleaned,
            timestamp=turn.timestamp,
            model=turn.model,
            tool_calls_stripped=turn.tool_calls_stripped,
            thinking_stripped=turn.thinking_stripped,
            citations=list(turn.citations),
            raw_chars=max(turn.raw_chars, len(turn.text)),
            retained_chars=len(cleaned),
            noise_tags=list(dict.fromkeys([*turn.noise_tags, *tags])),
            metadata=dict(turn.metadata),
        )
        kept_turns.append(new_turn)

    retained_chars = sum(len(t.text) for t in kept_turns)
    tokens_after = sum(estimate_tokens(t.text) for t in kept_turns)

    prev = conversation.noise_report
    conversation.turns = kept_turns
    conversation.noise_report = NoiseReport(
        raw_events=max(prev.raw_events, len(kept_turns) + prev.dropped_events + dropped_here),
        retained_turns=len(kept_turns),
        dropped_events=prev.dropped_events + dropped_here,
        tool_blocks_stripped=prev.tool_blocks_stripped,
        thinking_blocks_stripped=prev.thinking_blocks_stripped,
        raw_chars=max(raw_chars, retained_chars),
        retained_chars=retained_chars,
        estimated_tokens_before=max(tokens_before, tokens_after),
        estimated_tokens_after=tokens_after,
    )
    return conversation
