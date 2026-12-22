"""Stateless, read-only local AI agent session discovery for Alder (MIT).

Scans standard local transcript directories without touching live SQLite DBs:
- Claude Code: `~/.claude/projects/*/*.jsonl`
- Codex CLI:   `~/.codex/sessions/**/*.jsonl`
- Antigravity: `~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl`
- Cursor (opt-in): `~/.cursor/projects/*/agent-transcripts/**/*.jsonl` (never `state.vscdb`)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from alder.models import SourceTool
from alder.parsers import assert_safe_source_filename, parse_file
from alder.parsers.base import Conversation, unix_to_iso
from alder.schema import NodeAnchor

DEFAULT_DISCOVERY_TOOLS: tuple[SourceTool, ...] = (
    SourceTool.CLAUDE_CODE,
    SourceTool.CODEX,
    SourceTool.ANTIGRAVITY,
)

_HIGH_SIGNAL_TERMS = (
    "decision",
    "conclusion",
    "architecture",
    "trade-off",
    "tradeoff",
    "root cause",
    "design",
    "why ",
    "决定",
    "结论",
    "架构",
    "权衡",
    "原理",
    "总结",
)


@dataclass(slots=True)
class DiscoveredSession:
    session_id: str
    source_tool: SourceTool
    file_path: str
    title: str
    project_label: str
    git_branch: str | None
    created_at: str | None
    updated_at: str | None
    file_size: int
    mtime_ns: int
    turn_count: int
    noise_reduction_ratio: float
    estimated_tokens: int
    signal_score: str  # "high" | "medium" | "low"
    is_subagent: bool = False
    anchors: list[NodeAnchor] = field(default_factory=list)
    preview_excerpt: str = ""
    search_text: str = ""

    def to_dict(self, *, include_search_text: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "session_id": self.session_id,
            "source_tool": self.source_tool.value,
            "file_path": self.file_path,
            "title": self.title,
            "project_label": self.project_label,
            "git_branch": self.git_branch,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "file_size": self.file_size,
            "mtime_ns": self.mtime_ns,
            "turn_count": self.turn_count,
            "noise_reduction_ratio": self.noise_reduction_ratio,
            "estimated_tokens": self.estimated_tokens,
            "signal_score": self.signal_score,
            "is_subagent": self.is_subagent,
            "anchors": [
                {"tree_id": a.tree_id, "node_id": a.node_id, "token": a.format()}
                for a in self.anchors
            ],
            "preview_excerpt": self.preview_excerpt,
        }
        if include_search_text:
            out["search_text"] = self.search_text
        return out


def _infer_project_label(conv: Conversation, path: Path) -> str:
    cwd = conv.metadata.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return Path(cwd).name or cwd

    if conv.source_tool == SourceTool.CLAUDE_CODE:
        # Parent directory under ~/.claude/projects/<encoded-path>/
        slug = path.parent.name
        parts = [p for p in slug.split("-") if p]
        return parts[-1] if parts else slug

    if conv.source_tool == SourceTool.CURSOR:
        # ~/.cursor/projects/<slug>/agent-transcripts/...
        for ancestor in path.parents:
            if ancestor.parent.name == "projects":
                return ancestor.name

    if conv.source_tool == SourceTool.ANTIGRAVITY:
        return "Antigravity"

    return conv.source_tool.value


def _compute_signal_score(conv: Conversation) -> str:
    retained = conv.noise_report.retained_chars
    if not conv.turns or retained < 60:
        return "low"
    combined = "\n".join(t.text for t in conv.turns[:8]).lower()
    if retained >= 260 or any(kw in combined for kw in _HIGH_SIGNAL_TERMS):
        return "high"
    return "medium"


def _iter_tool_candidate_files(home: Path, tools: tuple[SourceTool, ...]) -> list[tuple[SourceTool, Path]]:
    found: list[tuple[SourceTool, Path]] = []

    if SourceTool.CLAUDE_CODE in tools:
        cc_root = home / ".claude" / "projects"
        if cc_root.is_dir():
            for p in cc_root.glob("*/*.jsonl"):
                if p.is_file():
                    found.append((SourceTool.CLAUDE_CODE, p))

    if SourceTool.CODEX in tools:
        cx_root = home / ".codex" / "sessions"
        if cx_root.is_dir():
            for p in cx_root.glob("**/*.jsonl"):
                if p.is_file():
                    found.append((SourceTool.CODEX, p))

    if SourceTool.ANTIGRAVITY in tools:
        ag_root = home / ".gemini" / "antigravity" / "brain"
        if ag_root.is_dir():
            for p in ag_root.glob("*/.system_generated/logs/transcript.jsonl"):
                if p.is_file():
                    found.append((SourceTool.ANTIGRAVITY, p))

    if SourceTool.CURSOR in tools:
        cur_root = home / ".cursor" / "projects"
        if cur_root.is_dir():
            for p in cur_root.glob("*/agent-transcripts/**/*.jsonl"):
                if p.is_file():
                    found.append((SourceTool.CURSOR, p))

    return found


def discover_local_sessions(
    *,
    home: str | Path | None = None,
    tools: Iterable[SourceTool | str] = DEFAULT_DISCOVERY_TOOLS,
    include_subagents: bool = False,
    previous_stats: dict[str, tuple[int, int]] | None = None,
    limit: int = 200,
) -> list[DiscoveredSession]:
    """Discover and summarize local AI agent sessions incrementally (read-only).

    Parameters:
        home: Override home directory (defaults to `Path.home()`).
        tools: Subset of local tools to scan (`claude_code`, `codex`, `antigravity`, optional `cursor`).
        include_subagents: When False (default), hides Antigravity child/subagent sessions.
        previous_stats: Optional mapping `{file_path: (mtime_ns, file_size)}` to skip unchanged files in <1ms.
        limit: Max number of newest files to inspect.
    """
    home_dir = Path(home).expanduser() if home is not None else Path.home()
    resolved_tools = tuple(
        t if isinstance(t, SourceTool) else SourceTool.coerce(str(t)) for t in tools
    )
    prev = previous_stats or {}

    candidates = _iter_tool_candidate_files(home_dir, resolved_tools)
    # Stat and sort newest-first
    statted: list[tuple[int, int, SourceTool, Path]] = []
    for tool, path in candidates:
        try:
            assert_safe_source_filename(path)
            st = path.stat()
            if st.st_size <= 0:
                continue
            statted.append((st.st_mtime_ns, st.st_size, tool, path))
        except (OSError, ValueError):
            continue

    statted.sort(key=lambda item: item[0], reverse=True)
    results: list[DiscoveredSession] = []

    for mtime_ns, file_size, tool, path in statted[: max(1, limit)]:
        path_str = str(path)
        if prev.get(path_str) == (mtime_ns, file_size):
            continue

        try:
            convs = parse_file(path, source=tool, filter_noise=True)
        except Exception:
            continue

        for conv in convs:
            is_subagent = bool(conv.metadata.get("is_subagent", False))
            if is_subagent and not include_subagents:
                continue
            if not conv.turns:
                continue

            assistant_preview = next((t.text for t in conv.turns if t.role == "assistant"), conv.turns[0].text)
            excerpt = " ".join(assistant_preview.split())[:220]
            search_text = "\n".join(t.text for t in conv.turns)[:16000]
            updated_at = conv.updated_at or unix_to_iso(mtime_ns / 1e9)
            created_at = conv.created_at or updated_at

            results.append(
                DiscoveredSession(
                    session_id=f"{tool.value}:{conv.id}",
                    source_tool=tool,
                    file_path=path_str,
                    title=conv.title,
                    project_label=_infer_project_label(conv, path),
                    git_branch=conv.metadata.get("git_branch"),
                    created_at=created_at,
                    updated_at=updated_at,
                    file_size=file_size,
                    mtime_ns=mtime_ns,
                    turn_count=len(conv.turns),
                    noise_reduction_ratio=conv.noise_report.char_reduction_ratio,
                    estimated_tokens=conv.noise_report.estimated_tokens_after,
                    signal_score=_compute_signal_score(conv),
                    is_subagent=is_subagent,
                    anchors=list(conv.anchors),
                    preview_excerpt=excerpt,
                    search_text=search_text,
                )
            )

    return results
