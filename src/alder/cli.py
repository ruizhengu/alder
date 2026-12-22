"""Command-line interface for Alder open plumbing (parsers, exporters, validation, anchors, MCP)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from alder.discovery import DEFAULT_DISCOVERY_TOOLS, discover_local_sessions
from alder.exporters import export_okf_bundle
from alder.followup import build_followup_handoff
from alder.models import QuestionStatus, TopicTree
from alder.parsers import parse_directory, parse_file
from alder.schema import validate_topic_tree


def _load_tree(path: str | Path) -> TopicTree:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return TopicTree.from_dict(raw)


def _cmd_parse(args: argparse.Namespace) -> int:
    target = Path(args.path)
    if target.is_dir():
        convs = parse_directory(target, filter_noise=not args.no_filter)
    else:
        convs = parse_file(target, source=args.source, filter_noise=not args.no_filter)

    payload = [c.to_dict() for c in convs]
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for c in convs:
            nr = c.noise_report
            pct = nr.char_reduction_ratio * 100
            print(
                f"[{c.source_tool.value}] {c.title} | turns={len(c.turns)} "
                f"| stripped_tools={nr.tool_blocks_stripped} | noise_reduction={pct:.1f}% "
                f"| tokens={nr.estimated_tokens_after}"
            )
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    raw = json.loads(Path(args.tree).read_text(encoding="utf-8"))
    errors = validate_topic_tree(raw)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(f"OK: '{args.tree}' conforms to alder.topic_tree.v0.1")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    tree = _load_tree(args.tree)
    result = export_okf_bundle(
        tree,
        args.out,
        include_canvas=not args.no_canvas,
        canvas_mode=args.canvas_mode,
        canvas_direction=args.direction,
    )
    summary = {
        "output_dir": str(result.output_dir),
        "root_index": str(result.root_index),
        "log_file": str(result.log_file),
        "topic_count": len(result.topic_files),
        "canvas_file": str(result.canvas_file) if result.canvas_file else None,
        "json_snapshot": str(result.json_snapshot) if result.json_snapshot else None,
    }
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(f"Exported OKF v0.3 bundle ({summary['topic_count']} topics) -> {result.output_dir}")
        if result.canvas_file:
            print(f"Exported JSON Canvas 1.0 -> {result.canvas_file}")
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    tree = _load_tree(args.tree)
    print(f"{tree.title} ({tree.id}) — rev {tree.revision}")
    for node, depth in tree.walk_preorder():
        indent = "  " * depth
        tools = ",".join(t.value for t in node.source_tools) or "-"
        open_q = sum(1 for q in node.open_questions if q.status == QuestionStatus.OPEN)
        pin = " [PINNED]" if node.pinned else ""
        print(
            f"{indent}- {node.title} ({node.id}){pin} "
            f"[tools: {tools} | conclusions: {len(node.conclusions)} | open_q: {open_q}]"
        )
    return 0


def _cmd_anchor(args: argparse.Namespace) -> int:
    tree = _load_tree(args.tree)
    handoff = build_followup_handoff(
        tree,
        args.node,
        target_tool=args.tool,
        question=args.question or "",
    )
    if args.json:
        print(json.dumps(handoff.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(f"Mode: {handoff.handoff_mode}")
        print(f"Anchor: {handoff.anchor}")
        if handoff.launch_url:
            print(f"URL: {handoff.launch_url}")
        if handoff.cli_command:
            print(f"CLI: {handoff.cli_command}")
        print(f"Note: {handoff.note}")
        print("\n--- Structured Context Prompt ---")
        print(handoff.prompt_text)
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    tools = (
        [t.strip() for t in args.tools.split(",") if t.strip()]
        if args.tools
        else list(DEFAULT_DISCOVERY_TOOLS)
    )
    sessions = discover_local_sessions(
        home=args.home,
        tools=tools,
        include_subagents=args.include_subagents,
        limit=args.limit,
    )
    if args.json:
        print(json.dumps([s.to_dict() for s in sessions], indent=2, ensure_ascii=False))
    else:
        if not sessions:
            print("No local agent sessions discovered.")
        for s in sessions:
            pct = s.noise_reduction_ratio * 100
            sub_tag = " [subagent]" if s.is_subagent else ""
            print(
                f"[{s.source_tool.value}] {s.title}{sub_tag} | project={s.project_label} "
                f"| turns={s.turn_count} | signal={s.signal_score} | noise_filtered={pct:.0f}%"
            )
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    from alder.mcp_server import run_stdio_server

    run_stdio_server(Path(args.dir))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alder",
        description="Alder open plumbing: parse AI chats, validate topic trees, export OKF & JSON Canvas, run local MCP.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_parse = sub.add_parser("parse", help="Parse and noise-filter AI chat exports or CLI transcripts.")
    p_parse.add_argument("path", help="File or directory to parse.")
    p_parse.add_argument("--source", default=None, help="Explicit source tool override.")
    p_parse.add_argument("--no-filter", action="store_true", help="Disable CLI tool-call noise filter.")
    p_parse.add_argument("--json", action="store_true", help="Emit full JSON to stdout.")
    p_parse.add_argument("--out", default=None, help="Write parsed JSON to file.")
    p_parse.set_defaults(func=_cmd_parse)

    p_val = sub.add_parser("validate", help="Validate a canonical TopicTree JSON file.")
    p_val.add_argument("tree", help="Path to topic tree JSON.")
    p_val.set_defaults(func=_cmd_validate)

    p_exp = sub.add_parser("export", help="Export a TopicTree JSON to OKF v0.3 Markdown + JSON Canvas 1.0.")
    p_exp.add_argument("tree", help="Path to topic tree JSON.")
    p_exp.add_argument("--out", required=True, help="Output directory for OKF bundle.")
    p_exp.add_argument("--no-canvas", action="store_true", help="Skip JSON Canvas 1.0 export.")
    p_exp.add_argument("--canvas-mode", choices=["file", "text"], default="file")
    p_exp.add_argument("--direction", choices=["TB", "LR"], default="TB")
    p_exp.add_argument("--json", action="store_true", help="Emit JSON export summary.")
    p_exp.set_defaults(func=_cmd_export)

    p_ins = sub.add_parser("inspect", help="Print a readable outline of a TopicTree JSON.")
    p_ins.add_argument("tree", help="Path to topic tree JSON.")
    p_ins.set_defaults(func=_cmd_inspect)

    p_anc = sub.add_parser("anchor", help="Generate a closed-loop follow-up prompt & Node Anchor for a node.")
    p_anc.add_argument("tree", help="Path to topic tree JSON.")
    p_anc.add_argument("--node", required=True, help="Target TopicNode ID.")
    p_anc.add_argument("--tool", default="claude", help="Target AI tool (chatgpt|claude|perplexity|gemini|claude_code|codex|cursor).")
    p_anc.add_argument("--question", default="", help="Optional follow-up question.")
    p_anc.add_argument("--json", action="store_true", help="Emit JSON handoff.")
    p_anc.set_defaults(func=_cmd_anchor)

    p_scan = sub.add_parser(
        "scan",
        help="Discover local Claude Code, Codex CLI, and Antigravity sessions (read-only).",
    )
    p_scan.add_argument(
        "--tools",
        default=None,
        help="Comma-separated tools (default: claude_code,codex,antigravity; optional: cursor).",
    )
    p_scan.add_argument("--home", default=None, help="Override home directory.")
    p_scan.add_argument("--include-subagents", action="store_true", help="Include Antigravity subagent transcripts.")
    p_scan.add_argument("--limit", type=int, default=50, help="Max sessions to inspect.")
    p_scan.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_scan.set_defaults(func=_cmd_scan)

    p_mcp = sub.add_parser("mcp", help="Run the local stdio MCP server against exported TopicTree folders.")
    p_mcp.add_argument("--dir", required=True, help="Directory containing exported Alder Topic Tree bundles.")
    p_mcp.set_defaults(func=_cmd_mcp)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
