"""Stateless parser for pasted Perplexity threads and generic Markdown Q&A."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from alder.models import SourceTool
from alder.parsers.base import Conversation, NoiseReport, Turn
from alder.parsers.noise_filter import NoiseFilterConfig, apply_noise_filter
from alder.schema import NodeAnchor, estimate_tokens, extract_node_anchors

_SPEAKER_HEADING_RE = re.compile(
    r"^(?:#{1,4}\s*|\*\*)?(?P<label>"
    r"user|human|you|question|q|prompt|"
    r"assistant|ai|perplexity|claude|chatgpt|gemini|answer|a|"
    r"用户|提问|问题|助手|回答"
    r")(?:\*\*)?(?:\s*[:：]\s*(?P<rest>.*)|\s*$)",
    re.IGNORECASE,
)

_CITATION_URL_RE = re.compile(r"https?://[^\s)\]>]+")
_PERPLEXITY_HINT_RE = re.compile(r"(?:perplexity\.ai|\[\d+\]\s*https?://|^sources\s*:)", re.IGNORECASE | re.MULTILINE)


def _label_to_role(label: str) -> str:
    low = label.strip().lower()
    if low in {"user", "human", "you", "question", "q", "prompt", "用户", "提问", "问题"}:
        return "user"
    return "assistant"


def parse_markdown_paste(
    text: str,
    *,
    title: str | None = None,
    source_tool: SourceTool | None = None,
    source_path: str | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    """Parse pasted Perplexity or Markdown Q&A into a normalized Conversation."""
    raw_text = text or ""
    detected_tool = source_tool
    if detected_tool is None:
        detected_tool = (
            SourceTool.PERPLEXITY
            if _PERPLEXITY_HINT_RE.search(raw_text)
            else SourceTool.MARKDOWN
        )

    lines = raw_text.splitlines()
    extracted_title = title
    turns_raw: list[tuple[str, list[str]]] = []
    current_role: str | None = None
    current_buf: list[str] = []

    for line in lines:
        stripped = line.strip()
        if extracted_title is None and stripped.startswith("# ") and not _SPEAKER_HEADING_RE.match(stripped):
            extracted_title = stripped[2:].strip()
            continue

        m = _SPEAKER_HEADING_RE.match(stripped)
        if m:
            if current_role is not None and current_buf:
                turns_raw.append((current_role, current_buf))
            current_role = _label_to_role(m.group("label"))
            current_buf = []
            rest = (m.group("rest") or "").strip()
            if rest:
                current_buf.append(rest)
            continue

        if current_role is None:
            # Handle Perplexity style where the first H1/H2 is the user's question
            if stripped.startswith("## ") and len(stripped) > 4:
                current_role = "user"
                current_buf = [stripped[3:].strip()]
                turns_raw.append((current_role, current_buf))
                current_role = "assistant"
                current_buf = []
                continue
            if stripped:
                current_role = "assistant"
                current_buf.append(line)
        else:
            current_buf.append(line)

    if current_role is not None and current_buf:
        turns_raw.append((current_role, current_buf))

    turns: list[Turn] = []
    anchors: list[NodeAnchor] = []
    seen_anchors: set[tuple[str | None, str]] = set()

    for idx, (role, buf) in enumerate(turns_raw):
        body = "\n".join(buf).strip()
        if not body:
            continue
        citations = list(dict.fromkeys(_CITATION_URL_RE.findall(body)))
        for anchor in extract_node_anchors(body):
            key = (anchor.tree_id, anchor.node_id)
            if key not in seen_anchors:
                seen_anchors.add(key)
                anchors.append(anchor)
        turns.append(
            Turn(
                id=f"md_{idx}",
                index=len(turns),
                role=role,
                text=body,
                citations=citations,
                raw_chars=len(body),
                retained_chars=len(body),
            )
        )

    digest = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:12]
    first_user = next((t.text for t in turns if t.role == "user"), "")
    final_title = (
        extracted_title
        or (first_user.splitlines()[0][:80].strip() if first_user else "")
        or f"Pasted {detected_tool.value.title()} Note {digest[:6]}"
    )

    conv = Conversation(
        id=f"{detected_tool.value}_{digest}",
        title=final_title,
        source_tool=detected_tool,
        turns=turns,
        source_path=source_path,
        anchors=anchors,
        noise_report=NoiseReport(
            raw_events=len(turns_raw),
            retained_turns=len(turns),
            dropped_events=max(0, len(turns_raw) - len(turns)),
            raw_chars=len(raw_text),
            retained_chars=sum(len(t.text) for t in turns),
            estimated_tokens_before=estimate_tokens(raw_text),
            estimated_tokens_after=sum(estimate_tokens(t.text) for t in turns),
        ),
    )
    if filter_noise:
        conv = apply_noise_filter(conv, noise_config)
    return conv


def parse_markdown_file(
    path: str | Path,
    *,
    source_tool: SourceTool | None = None,
    filter_noise: bool = True,
    noise_config: NoiseFilterConfig | None = None,
) -> Conversation:
    p = Path(path)
    return parse_markdown_paste(
        p.read_text(encoding="utf-8"),
        source_tool=source_tool,
        source_path=str(p),
        filter_noise=filter_noise,
        noise_config=noise_config,
    )
