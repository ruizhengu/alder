"""Normalized conversation data structures shared across all Alder parsers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import re
from typing import Any, Iterable

from alder.models import SourceTool
from alder.schema import NodeAnchor, estimate_tokens, extract_node_anchors

_ANCHOR_STRIP_RE = re.compile(r"\[alder:node=[^\]]+\]")
_BARE_PATH_RE = re.compile(r"^(?:~|/|[A-Za-z]:\\)\S+$")
_BARE_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)
_TRIVIAL_GREETINGS = {"hi", "hello", "hey", "yo", "test", "ping", "ok", "thanks", "你好", "您好", "测试"}


def derive_readable_title(turns: Iterable["Turn"], fallback: str, *, max_len: int = 84) -> str:
    """Derive a clean, human-readable session title from turns without an LLM.

    Skips bare slash commands (`/goal`), bare file paths, URLs, Node Anchors,
    and tiny greetings; falls back to the first clean assistant heading/line
    before ever falling back to a UUID label.
    """
    turn_list = list(turns)

    def _clean_line(raw: str) -> str:
        s = _ANCHOR_STRIP_RE.sub("", raw or "").strip()
        s = re.sub(r"^[#>*\-\s`]+", "", s).strip()
        s = re.sub(r"[*_`]+$", "", s).strip()
        s = re.sub(r"\s+", " ", s)
        return s

    def _is_meaningful(line: str) -> bool:
        if len(line) < 6:
            return False
        if line.lower() in _TRIVIAL_GREETINGS:
            return False
        if line.startswith("/") and " " not in line and len(line) <= 28:
            return False
        if _BARE_PATH_RE.match(line) or _BARE_URL_RE.match(line):
            return False
        # Skip raw system/XML tags or JSON dumps
        if line.startswith(("<", "{", "[")):
            return False
        return True

    def _clip(text: str) -> str:
        if len(text) <= max_len:
            return text
        cut = text[: max_len - 1].rsplit(" ", 1)[0].strip()
        return (cut if len(cut) >= max_len // 2 else text[: max_len - 1].strip()) + "…"

    # 1. Try meaningful lines from the first user turn
    for t in turn_list:
        if t.role != "user":
            continue
        for raw_line in t.text.splitlines():
            cleaned = _clean_line(raw_line)
            if _is_meaningful(cleaned):
                return _clip(cleaned)

    # 2. Fallback: first Markdown heading or meaningful line from first assistant turn
    for t in turn_list:
        if t.role != "assistant":
            continue
        for raw_line in t.text.splitlines():
            stripped = raw_line.strip()
            if stripped.startswith("#"):
                cleaned = _clean_line(stripped)
                if _is_meaningful(cleaned):
                    return _clip(cleaned)
        for raw_line in t.text.splitlines():
            cleaned = _clean_line(raw_line)
            if _is_meaningful(cleaned):
                return _clip(cleaned)

    return fallback


def collect_anchors(texts: Iterable[str]) -> list[NodeAnchor]:
    """Collect deduplicated NodeAnchor references in order across multiple texts."""
    seen: set[tuple[str | None, str]] = set()
    anchors: list[NodeAnchor] = []
    for text in texts:
        for anchor in extract_node_anchors(text):
            key = (anchor.tree_id, anchor.node_id)
            if key not in seen:
                seen.add(key)
                anchors.append(anchor)
    return anchors


def iter_jsonl_objects(lines: Iterable[str]) -> tuple[list[dict[str, Any]], int]:
    """Parse valid JSON dict objects from JSONL lines, returning (objects, raw_chars)."""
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
    return events, raw_chars


def unix_to_iso(ts: float | int | None) -> str | None:
    """Convert Unix epoch seconds to an ISO 8601 UTC timestamp."""
    if ts is None:
        return None
    try:
        dt = datetime.fromtimestamp(float(ts), tz=timezone.utc).replace(microsecond=0)
        return dt.isoformat().replace("+00:00", "Z")
    except (ValueError, OSError, OverflowError, TypeError):
        return None


@dataclass(slots=True)
class Turn:
    id: str
    index: int
    role: str  # "user" | "assistant" | "system"
    text: str
    timestamp: str | None = None
    model: str | None = None
    tool_calls_stripped: int = 0
    thinking_stripped: bool = False
    citations: list[str] = field(default_factory=list)
    raw_chars: int = 0
    retained_chars: int = 0
    noise_tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.retained_chars == 0 and self.text:
            self.retained_chars = len(self.text)
        if self.raw_chars < self.retained_chars:
            self.raw_chars = self.retained_chars

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "index": self.index,
            "role": self.role,
            "text": self.text,
            "timestamp": self.timestamp,
            "model": self.model,
            "tool_calls_stripped": self.tool_calls_stripped,
            "thinking_stripped": self.thinking_stripped,
            "citations": list(self.citations),
            "raw_chars": self.raw_chars,
            "retained_chars": self.retained_chars,
            "noise_tags": list(self.noise_tags),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Turn":
        return cls(
            id=str(data["id"]),
            index=int(data.get("index", 0)),
            role=str(data.get("role", "assistant")),
            text=str(data.get("text", "")),
            timestamp=data.get("timestamp"),
            model=data.get("model"),
            tool_calls_stripped=int(data.get("tool_calls_stripped", 0)),
            thinking_stripped=bool(data.get("thinking_stripped", False)),
            citations=[str(c) for c in data.get("citations", [])],
            raw_chars=int(data.get("raw_chars", 0)),
            retained_chars=int(data.get("retained_chars", 0)),
            noise_tags=[str(t) for t in data.get("noise_tags", [])],
            metadata=dict(data.get("metadata", {})),
        )


@dataclass(slots=True)
class NoiseReport:
    raw_events: int = 0
    retained_turns: int = 0
    dropped_events: int = 0
    tool_blocks_stripped: int = 0
    thinking_blocks_stripped: int = 0
    raw_chars: int = 0
    retained_chars: int = 0
    estimated_tokens_before: int = 0
    estimated_tokens_after: int = 0

    @property
    def char_reduction_ratio(self) -> float:
        if self.raw_chars <= 0:
            return 0.0
        reduced = max(0, self.raw_chars - self.retained_chars)
        return round(reduced / self.raw_chars, 4)

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_events": self.raw_events,
            "retained_turns": self.retained_turns,
            "dropped_events": self.dropped_events,
            "tool_blocks_stripped": self.tool_blocks_stripped,
            "thinking_blocks_stripped": self.thinking_blocks_stripped,
            "raw_chars": self.raw_chars,
            "retained_chars": self.retained_chars,
            "char_reduction_ratio": self.char_reduction_ratio,
            "estimated_tokens_before": self.estimated_tokens_before,
            "estimated_tokens_after": self.estimated_tokens_after,
        }


@dataclass(slots=True)
class Conversation:
    id: str
    title: str
    source_tool: SourceTool
    turns: list[Turn] = field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None
    source_path: str | None = None
    anchors: list[NodeAnchor] = field(default_factory=list)
    noise_report: NoiseReport = field(default_factory=NoiseReport)
    metadata: dict[str, Any] = field(default_factory=dict)

    def estimated_tokens(self) -> int:
        return sum(estimate_tokens(t.text) for t in self.turns)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "source_tool": self.source_tool.value,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "source_path": self.source_path,
            "anchors": [
                {"tree_id": a.tree_id, "node_id": a.node_id, "token": a.format()}
                for a in self.anchors
            ],
            "noise_report": self.noise_report.to_dict(),
            "metadata": dict(self.metadata),
            "turns": [t.to_dict() for t in self.turns],
        }
