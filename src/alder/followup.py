"""Honest closed-loop cross-tool follow-up handoff generator.

Guardrail (v0.1):
- Primary handoff is ALWAYS Copy Structured Context + Node Anchor + Open App/URL.
- `?q=` URL pre-fill is used ONLY as a fast path for Perplexity and short ChatGPT prompts
  (<= 1,800 encoded chars).
- `claude.ai/new?q=` is deprecated and Gemini has no `?q=` param: both strictly use
  `copy_and_open`.
- Local coding CLIs (`claude_code`, `codex`) emit ready-to-run shell commands.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus

from alder.models import QuestionStatus, SourceTool, TopicTree
from alder.schema import format_node_anchor

MAX_QUERY_URL_LENGTH = 1800


@dataclass(slots=True)
class FollowUpHandoff:
    target_tool: str
    handoff_mode: str  # "url_prefill" | "copy_and_open" | "cli_command"
    anchor: str
    prompt_text: str
    launch_url: str | None = None
    cli_command: str | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_tool": self.target_tool,
            "handoff_mode": self.handoff_mode,
            "anchor": self.anchor,
            "prompt_text": self.prompt_text,
            "launch_url": self.launch_url,
            "cli_command": self.cli_command,
            "note": self.note,
        }


def build_structured_context_prompt(
    tree: TopicTree,
    node_id: str,
    *,
    question: str = "",
    max_conclusions: int = 6,
) -> tuple[str, str]:
    """Return (anchor, structured_prompt_text) for continuing a TopicNode branch."""
    node = tree.get_node(node_id)
    if node is None:
        raise KeyError(f"Node '{node_id}' not found in tree '{tree.id}'")

    anchor = format_node_anchor(node.id, tree.id)
    ancestors = tree.ancestors_of(node.id)
    path_str = " > ".join([*(a.title for a in ancestors), node.title])

    lines = [
        anchor,
        f"Topic: {path_str} (from '{tree.title}')",
    ]
    if node.summary:
        lines.append(f"Summary: {node.summary}")

    if node.conclusions:
        lines.append("Current Conclusions:")
        for c in node.conclusions[:max_conclusions]:
            lines.append(f"- {c.text}")

    open_qs = [q for q in node.open_questions if q.status == QuestionStatus.OPEN]
    if open_qs:
        lines.append("Open Questions:")
        for q in open_qs[:4]:
            lines.append(f"- {q.question}")

    if question.strip():
        lines.extend(["", f"Follow-up question: {question.strip()}"])
    else:
        lines.extend(["", "Follow-up question: "])

    return anchor, "\n".join(lines)


_WEB_PREFILL_TARGETS: dict[str, tuple[str, str, str]] = {
    "perplexity": (
        "https://www.perplexity.ai/search?q=",
        "https://www.perplexity.ai/",
        "Opens Perplexity with pre-filled structured context and Node Anchor.",
    ),
    "chatgpt": (
        "https://chatgpt.com/?q=",
        "https://chatgpt.com/",
        "Fast path for short ChatGPT web prompts with Node Anchor.",
    ),
}

_WEB_COPY_TARGETS: dict[str, tuple[str, str]] = {
    "claude": (
        "https://claude.ai/new",
        "claude.ai/new?q= is deprecated; copy structured context + Node Anchor and paste into Claude.",
    ),
    "gemini": (
        "https://gemini.google.com/app",
        "Gemini has no ?q= pre-fill; copy structured context + Node Anchor and paste into Gemini.",
    ),
}

_CLI_TARGETS: dict[str, tuple[str, str]] = {
    "claude_code": ("claude", "Run in your project directory to continue this branch in Claude Code."),
    "claude-code": ("claude", "Run in your project directory to continue this branch in Claude Code."),
    "codex": ("codex", "Run in your project directory to continue this branch in Codex CLI."),
}


def build_followup_handoff(
    tree: TopicTree,
    node_id: str,
    *,
    target_tool: str | SourceTool,
    question: str = "",
) -> FollowUpHandoff:
    """Create an honest, platform-accurate follow-up handoff for a TopicNode."""
    anchor, prompt_text = build_structured_context_prompt(tree, node_id, question=question)
    raw_target = target_tool.value if isinstance(target_tool, SourceTool) else str(target_tool).strip().lower()

    if raw_target in _WEB_PREFILL_TARGETS:
        prefill_prefix, fallback_url, note = _WEB_PREFILL_TARGETS[raw_target]
        prefill_url = f"{prefill_prefix}{quote_plus(prompt_text)}"
        if len(prefill_url) <= MAX_QUERY_URL_LENGTH:
            return FollowUpHandoff(
                target_tool=raw_target,
                handoff_mode="url_prefill",
                anchor=anchor,
                prompt_text=prompt_text,
                launch_url=prefill_url,
                note=note,
            )
        return FollowUpHandoff(
            target_tool=raw_target,
            handoff_mode="copy_and_open",
            anchor=anchor,
            prompt_text=prompt_text,
            launch_url=fallback_url,
            note=f"Prompt exceeds safe ?q= URL length; copy prompt_text and paste into {raw_target}.",
        )

    if raw_target in _WEB_COPY_TARGETS:
        launch_url, note = _WEB_COPY_TARGETS[raw_target]
        return FollowUpHandoff(
            target_tool=raw_target,
            handoff_mode="copy_and_open",
            anchor=anchor,
            prompt_text=prompt_text,
            launch_url=launch_url,
            note=note,
        )

    if raw_target in _CLI_TARGETS:
        binary, note = _CLI_TARGETS[raw_target]
        canonical = "claude_code" if binary == "claude" else binary
        return FollowUpHandoff(
            target_tool=canonical,
            handoff_mode="cli_command",
            anchor=anchor,
            prompt_text=prompt_text,
            cli_command=f"{binary} {shlex.quote(prompt_text)}",
            note=note,
        )

    return FollowUpHandoff(
        target_tool=raw_target or "cursor",
        handoff_mode="copy_and_open",
        anchor=anchor,
        prompt_text=prompt_text,
        note="Copy structured context + Node Anchor and paste into your target AI tool.",
    )
