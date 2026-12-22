"""Deterministic one-way exporter to Open Knowledge Format (`okf.md` v0.3).

Strictly follows OKF v0.3 rules:
- Concept files (`topics/*.md`) carry YAML frontmatter with mandatory `type: topic`
  plus OKF v0.3 provenance/lifecycle metadata and `alder_*` extension keys.
- ONLY the bundle-root `index.md` carries YAML frontmatter (`okf_version: "0.3"`).
- Subdirectory `topics/index.md` has NO YAML frontmatter.
- `log.md` has NO concept frontmatter and uses ISO 8601 date headings (`## YYYY-MM-DD`).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from alder.exporters.json_canvas import export_json_canvas
from alder.models import QuestionStatus, TopicNode, TopicTree
from alder.schema import ValidationError, format_node_anchor, validate_topic_tree

OKF_VERSION = "0.3"


@dataclass(slots=True)
class ExportResult:
    output_dir: Path
    root_index: Path
    log_file: Path
    topic_files: dict[str, Path]
    canvas_file: Path | None = None
    json_snapshot: Path | None = None


def slugify(text: str, fallback: str = "topic") -> str:
    """Create a filesystem-safe deterministic slug preserving ASCII alphanumerics."""
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    if ascii_part:
        return ascii_part[:48].strip("-")
    return fallback


def topic_filename(node: TopicNode) -> str:
    """Return deterministic, collision-safe filename inside `topics/` for a TopicNode."""
    clean_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", node.id)
    if len(clean_id) > 24:
        digest = hashlib.sha256(node.id.encode("utf-8")).hexdigest()[:8]
        short_id = f"{clean_id[:15]}_{digest}"
    else:
        short_id = clean_id
    slug = slugify(node.title, fallback="node")
    return f"{slug}--{short_id}.md"


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    s = str(value)
    # Quote strings safely via JSON-compatible double quotes (valid YAML 1.2)
    return json.dumps(s, ensure_ascii=False)


def _dump_frontmatter(fields: dict[str, Any]) -> str:
    lines = ["---"]
    for key, val in fields.items():
        if isinstance(val, list):
            if not val:
                lines.append(f"{key}: []")
            elif all(not isinstance(item, (dict, list)) for item in val):
                joined = ", ".join(_yaml_scalar(item) for item in val)
                lines.append(f"{key}: [{joined}]")
            else:
                lines.append(f"{key}:")
                for item in val:
                    if isinstance(item, dict):
                        items_iter = list(item.items())
                        if items_iter:
                            k0, v0 = items_iter[0]
                            lines.append(f"  - {k0}: {_yaml_scalar(v0)}")
                            for k, v in items_iter[1:]:
                                lines.append(f"    {k}: {_yaml_scalar(v)}")
                    else:
                        lines.append(f"  - {_yaml_scalar(item)}")
        elif isinstance(val, dict):
            lines.append(f"{key}:")
            for k, v in val.items():
                lines.append(f"  {k}: {_yaml_scalar(v)}")
        else:
            lines.append(f"{key}: {_yaml_scalar(val)}")
    lines.append("---")
    return "\n".join(lines)


def _render_topic_markdown(
    tree: TopicTree,
    node: TopicNode,
    file_map: dict[str, str],
) -> str:
    anchor = format_node_anchor(node.id, tree.id)
    sources_meta = [
        {
            "tool": p.source_tool.value,
            "conversation_id": p.conversation_id,
            "turn_id": p.turn_id,
        }
        for p in node.provenance
    ]

    fm = _dump_frontmatter(
        {
            "type": "topic",
            "title": node.title,
            "description": node.summary or f"Distilled topic node in {tree.title}.",
            "status": node.status.value,
            "tags": list(node.tags),
            "timestamp": node.updated_at or tree.updated_at,
            "sources": sources_meta,
            "generated": {
                "by": "alder",
                "at": tree.updated_at,
            },
            "alder_tree_id": tree.id,
            "alder_id": node.id,
            "alder_parent_id": node.parent_id,
            "alder_pinned": node.pinned,
            "alder_tools": [t.value for t in node.source_tools],
            "alder_anchor": anchor,
        }
    )

    lines: list[str] = [fm, "", f"# {node.title}", ""]

    # Breadcrumb navigation
    ancestors = tree.ancestors_of(node.id)
    if ancestors:
        crumbs = [f"[{a.title}]({Path(file_map[a.id]).name})" for a in ancestors if a.id in file_map]
        crumbs.append(f"**{node.title}**")
        lines.append(f"> Path: {' / '.join(crumbs)}")
        lines.append("")

    if node.source_tools:
        pills = " ".join(f"`{t.value}`" for t in node.source_tools)
        pin_badge = " · `pinned`" if node.pinned else ""
        lines.append(f"**Sources:** {pills}{pin_badge}")
        lines.append("")

    if node.summary:
        lines.extend([node.summary, ""])

    lines.append("## Conclusions")
    lines.append("")
    if node.conclusions:
        for c in node.conclusions:
            prov_note = f" *(sources: {', '.join(c.provenance_ids)})*" if c.provenance_ids else ""
            lines.append(f"- **[{c.confidence.value}]** {c.text}{prov_note}")
    else:
        lines.append("- *(No conclusions distilled yet.)*")
    lines.append("")

    if node.decision_rationales:
        lines.append("## Decision Rationale")
        lines.append("")
        for r in node.decision_rationales:
            lines.append(f"- **Decision:** {r.decision}")
            lines.append(f"  - **Why:** {r.rationale}")
            if r.alternatives_rejected:
                lines.append(f"  - **Alternatives rejected:** {', '.join(r.alternatives_rejected)}")
        lines.append("")

    lines.append("## Open Questions")
    lines.append("")
    if node.open_questions:
        for q in node.open_questions:
            box = "x" if q.status == QuestionStatus.RESOLVED else " "
            res_suffix = f" — **Resolved:** {q.resolution}" if q.resolution else ""
            lines.append(f"- [{box}] `{q.id}` {q.question}{res_suffix}")
    else:
        lines.append("- *(No open questions.)*")
    lines.append("")

    children = tree.children_of(node.id)
    if children:
        lines.append("## Subtopics")
        lines.append("")
        for ch in children:
            lines.append(f"- [{ch.title}]({Path(file_map[ch.id]).name})")
        lines.append("")

    if node.provenance:
        lines.append("## Provenance")
        lines.append("")
        for p in node.provenance:
            title_part = f" — {p.conversation_title}" if p.conversation_title else ""
            ts_part = f" ({p.timestamp})" if p.timestamp else ""
            excerpt_clean = " ".join(p.excerpt.split())[:240]
            lines.append(
                f"- `{p.id}` [{p.source_tool.value}] `{p.conversation_id}`#{p.turn_id}{title_part}{ts_part}: \"{excerpt_clean}\""
            )
        lines.append("")

    lines.extend(
        [
            "## Follow-Up Anchor",
            "",
            f"`{anchor}`",
            "",
        ]
    )
    return "\n".join(lines)


def _render_root_index(tree: TopicTree, file_map: dict[str, str], canvas_name: str | None) -> str:
    fm = _dump_frontmatter(
        {
            "okf_version": OKF_VERSION,
            "title": tree.title,
            "description": tree.description or f"Alder Topic Tree ({len(tree.nodes)} nodes).",
            "alder_tree_id": tree.id,
            "alder_schema_version": tree.schema_version,
            "alder_revision": tree.revision,
            "updated_at": tree.updated_at,
        }
    )
    tools = ", ".join(f"`{t.value}`" for t in tree.all_source_tools()) or "*(none)*"
    open_q_count = sum(
        1
        for n in tree.nodes
        for q in n.open_questions
        if q.status == QuestionStatus.OPEN
    )

    lines = [
        fm,
        "",
        f"# {tree.title}",
        "",
    ]
    if tree.description:
        lines.extend([tree.description, ""])

    lines.extend(
        [
            f"- **Nodes:** {len(tree.nodes)}",
            f"- **Open Questions:** {open_q_count}",
            f"- **Source Tools:** {tools}",
        ]
    )
    if canvas_name:
        lines.append(f"- **Visual Canvas:** [{canvas_name}]({canvas_name})")
    lines.extend(["", "## Topic Tree", ""])

    for node, depth in tree.walk_preorder():
        indent = "  " * depth
        rel = file_map[node.id]
        c_count = len(node.conclusions)
        q_open = sum(1 for q in node.open_questions if q.status == QuestionStatus.OPEN)
        meta = f" ({c_count} conclusions" + (f", {q_open} open Q" if q_open else "") + ")"
        lines.append(f"{indent}- [{node.title}]({rel}){meta}")

    lines.extend(["", "## Bundle Files", "", "- [Topics Directory](topics/index.md)", "- [Change Log](log.md)", ""])
    return "\n".join(lines)


def _render_topics_subindex(tree: TopicTree, file_map: dict[str, str]) -> str:
    """Subdirectory index.md strictly WITHOUT YAML frontmatter per OKF v0.3."""
    lines = [f"# Topics — {tree.title}", ""]
    for node, _ in tree.walk_preorder():
        fname = Path(file_map[node.id]).name
        summary = f" — {node.summary}" if node.summary else ""
        lines.append(f"- [{node.title}]({fname}){summary}")
    lines.append("")
    return "\n".join(lines)


def _render_log_md(tree: TopicTree, existing_log: str | None = None) -> str:
    """Chronological OKF log.md without concept frontmatter, preserving prior entries."""
    date_part = (tree.updated_at or "2026-01-01")[:10]
    total_conclusions = sum(len(n.conclusions) for n in tree.nodes)
    total_open = sum(
        1 for n in tree.nodes for q in n.open_questions if q.status == QuestionStatus.OPEN
    )
    entry = (
        f"- **Export** Generated deterministic OKF v{OKF_VERSION} bundle for `{tree.id}` "
        f"(revision {tree.revision}): {len(tree.nodes)} topic nodes, "
        f"{total_conclusions} conclusions, {total_open} open questions."
    )
    heading = f"## {date_part}"

    if existing_log and existing_log.strip():
        if entry in existing_log:
            return existing_log if existing_log.endswith("\n") else existing_log + "\n"
        if heading in existing_log:
            return existing_log.rstrip() + "\n" + entry + "\n"
        return existing_log.rstrip() + f"\n\n{heading}\n{entry}\n"

    return f"# Change Log\n\n{heading}\n{entry}\n"


def export_okf_bundle(
    tree: TopicTree,
    output_dir: str | Path,
    *,
    include_canvas: bool = True,
    canvas_mode: str = "file",
    canvas_direction: str = "TB",
    include_json: bool = True,
) -> ExportResult:
    """Deterministically export a validated TopicTree to an OKF v0.3 + JSON Canvas 1.0 bundle."""
    errors = validate_topic_tree(tree)
    if errors:
        raise ValidationError(errors)

    out_dir = Path(output_dir)
    topics_dir = out_dir / "topics"
    topics_dir.mkdir(parents=True, exist_ok=True)

    file_map: dict[str, str] = {
        node.id: f"topics/{topic_filename(node)}" for node, _ in tree.walk_preorder()
    }
    expected_names = {Path(rel).name for rel in file_map.values()} | {"index.md"}

    # Remove stale topic files left behind by deleted/merged nodes
    for old_md in topics_dir.glob("*.md"):
        if old_md.name not in expected_names:
            old_md.unlink()

    written_topics: dict[str, Path] = {}
    for node, _ in tree.walk_preorder():
        rel = file_map[node.id]
        target = out_dir / rel
        target.write_text(_render_topic_markdown(tree, node, file_map), encoding="utf-8")
        written_topics[node.id] = target

    # Subdirectory index.md (NO frontmatter!)
    (topics_dir / "index.md").write_text(
        _render_topics_subindex(tree, file_map), encoding="utf-8"
    )

    canvas_path: Path | None = None
    canvas_name: str | None = None
    if include_canvas:
        canvas_name = f"{slugify(tree.title, fallback='topic-tree')}.canvas"
        canvas_path = out_dir / canvas_name
        export_json_canvas(
            tree,
            canvas_path,
            mode=canvas_mode,
            topic_file_map=file_map,
            direction=canvas_direction,
        )

    root_index = out_dir / "index.md"
    root_index.write_text(
        _render_root_index(tree, file_map, canvas_name), encoding="utf-8"
    )

    log_file = out_dir / "log.md"
    existing_log = log_file.read_text(encoding="utf-8") if log_file.is_file() else None
    log_file.write_text(_render_log_md(tree, existing_log), encoding="utf-8")

    json_snapshot: Path | None = None
    if include_json:
        json_snapshot = out_dir / "alder-tree.json"
        json_snapshot.write_text(
            json.dumps(tree.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return ExportResult(
        output_dir=out_dir,
        root_index=root_index,
        log_file=log_file,
        topic_files=written_topics,
        canvas_file=canvas_path,
        json_snapshot=json_snapshot,
    )
