"""Local `stdio` MCP server (`alder-mcp`) for exported Alder Topic Tree folders.

Scope:
- Designed strictly for local desktop/CLI MCP clients (Claude Code, Cursor,
  Codex, Claude Desktop, ChatGPT Desktop) using newline-delimited JSON-RPC 2.0
  over stdin/stdout.
- Reads exported Alder Topic Tree directories (supporting both `alder-tree.json`
  and plain OKF v0.3 `index.md` + `topics/*.md` bundles with zero lock-in).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, TextIO

from alder.models import (
    Conclusion,
    ConfidenceLevel,
    DecisionRationale,
    OpenQuestion,
    ProvenanceRef,
    QuestionStatus,
    SourceTool,
    TopicNode,
    TopicTree,
)
from alder.schema import format_node_anchor

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "alder-mcp"
SERVER_VERSION = "0.1.0"


def _parse_simple_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Minimal zero-dependency YAML frontmatter parser for OKF Markdown bundles."""
    if not text.startswith("---\n"):
        return {}, text
    end_idx = text.find("\n---", 4)
    if end_idx == -1:
        return {}, text
    raw_fm = text[4:end_idx]
    body = text[end_idx + 4 :].lstrip("\n")
    meta: dict[str, Any] = {}
    for line in raw_fm.splitlines():
        if not line.strip() or line.startswith(" ") or line.startswith("-"):
            continue
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        key = key.strip()
        val_s = raw_val.strip()
        if not val_s:
            continue
        try:
            meta[key] = json.loads(val_s)
        except json.JSONDecodeError:
            if val_s in {"true", "false"}:
                meta[key] = val_s == "true"
            elif val_s == "null":
                meta[key] = None
            else:
                meta[key] = val_s.strip('"').strip("'")
    return meta, body


def _load_tree_from_okf_dir(bundle_dir: Path) -> TopicTree | None:
    """Load a TopicTree from either `alder-tree.json` or plain OKF `topics/*.md`."""
    json_path = bundle_dir / "alder-tree.json"
    if json_path.is_file():
        try:
            return TopicTree.from_dict(json.loads(json_path.read_text(encoding="utf-8")))
        except Exception as exc:
            print(f"[alder-mcp] Failed reading {json_path}: {exc}", file=sys.stderr)

    index_path = bundle_dir / "index.md"
    topics_dir = bundle_dir / "topics"
    if not index_path.is_file() or not topics_dir.is_dir():
        return None

    root_meta, _ = _parse_simple_frontmatter(index_path.read_text(encoding="utf-8"))
    tree_id = str(root_meta.get("alder_tree_id") or bundle_dir.name)
    tree_title = str(root_meta.get("title") or bundle_dir.name)
    tree_desc = str(root_meta.get("description") or "")

    nodes: list[TopicNode] = []
    root_id: str | None = None

    for md_path in sorted(topics_dir.glob("*.md")):
        if md_path.name == "index.md":
            continue
        meta, body = _parse_simple_frontmatter(md_path.read_text(encoding="utf-8"))
        if meta.get("type") != "topic":
            continue
        node_id = str(meta.get("alder_id") or md_path.stem)
        parent_id = meta.get("alder_parent_id")
        if parent_id is None and root_id is None:
            root_id = node_id

        # Extract conclusions, decision rationales, open questions, and provenance from OKF sections
        conclusions: list[Conclusion] = []
        decision_rationales: list[DecisionRationale] = []
        open_questions: list[OpenQuestion] = []
        provenance: list[ProvenanceRef] = []
        section = ""
        current_decision: str | None = None
        current_why: str | None = None
        current_rejected: list[str] = []

        def _flush_rationale() -> None:
            nonlocal current_decision, current_why, current_rejected
            if current_decision and current_why:
                decision_rationales.append(
                    DecisionRationale(
                        id=f"r_{len(decision_rationales) + 1}",
                        decision=current_decision,
                        rationale=current_why,
                        alternatives_rejected=list(current_rejected),
                    )
                )
            current_decision = None
            current_why = None
            current_rejected = []

        for line in body.splitlines():
            stripped = line.strip()
            if stripped.startswith("## "):
                _flush_rationale()
                section = stripped[3:].strip().lower()
                continue
            if section == "conclusions" and stripped.startswith("- ") and "No conclusions" not in stripped:
                conf = ConfidenceLevel.MEDIUM
                m_conf = re.match(r"^\-\s*\*\*\[(high|medium|low)\]\*\*\s*(.*)$", stripped)
                if m_conf:
                    conf = ConfidenceLevel(m_conf.group(1))
                    cleaned = m_conf.group(2)
                else:
                    cleaned = stripped[2:]
                cleaned = re.sub(r"\s*\*\(sources:[^)]+\)\*$", "", cleaned).strip()
                if cleaned:
                    conclusions.append(
                        Conclusion(
                            id=f"c_{len(conclusions) + 1}",
                            text=cleaned,
                            confidence=conf,
                        )
                    )
            elif section == "decision rationale":
                if stripped.startswith("- **Decision:**"):
                    _flush_rationale()
                    current_decision = stripped.removeprefix("- **Decision:**").strip()
                elif stripped.startswith("- **Why:**"):
                    current_why = stripped.removeprefix("- **Why:**").strip()
                elif stripped.startswith("- **Alternatives rejected:**"):
                    raw_rej = stripped.removeprefix("- **Alternatives rejected:**").strip()
                    current_rejected = [x.strip() for x in raw_rej.split(",") if x.strip()]
            elif section == "open questions" and stripped.startswith("- ["):
                resolved = stripped.startswith("- [x]") or stripped.startswith("- [X]")
                q_body = stripped[5:].strip()
                q_body = re.sub(r"^`[^`]+`\s*", "", q_body)
                resolution = None
                if "— **Resolved:**" in q_body:
                    q_body, resolution = [part.strip() for part in q_body.split("— **Resolved:**", 1)]
                open_questions.append(
                    OpenQuestion(
                        id=f"q_{len(open_questions) + 1}",
                        question=q_body,
                        status=QuestionStatus.RESOLVED if resolved else QuestionStatus.OPEN,
                        resolution=resolution,
                    )
                )
            elif section == "provenance" and stripped.startswith("- `"):
                m_prov = re.match(
                    r'^-\s*`([^`]+)`\s*\[([^\]]+)\]\s*`([^`]+)`#([^\s—(:]+).*?:\s*"(.*)"$',
                    stripped,
                )
                if m_prov:
                    provenance.append(
                        ProvenanceRef(
                            id=m_prov.group(1),
                            source_tool=SourceTool.coerce(m_prov.group(2)),
                            conversation_id=m_prov.group(3),
                            turn_id=m_prov.group(4),
                            role="assistant",
                            excerpt=m_prov.group(5),
                        )
                    )
        _flush_rationale()

        raw_tools = meta.get("alder_tools")
        tools = (
            [SourceTool.coerce(t) for t in raw_tools]
            if isinstance(raw_tools, list)
            else []
        )
        nodes.append(
            TopicNode(
                id=node_id,
                parent_id=str(parent_id) if parent_id is not None else None,
                title=str(meta.get("title") or md_path.stem),
                summary=str(meta.get("description") or ""),
                conclusions=conclusions,
                decision_rationales=decision_rationales,
                open_questions=open_questions,
                source_tools=tools,
                provenance=provenance,
                pinned=bool(meta.get("alder_pinned", False)),
            )
        )

    if not nodes:
        return None
    if root_id is None:
        root_id = nodes[0].id
        nodes[0].parent_id = None

    return TopicTree(
        id=tree_id,
        title=tree_title,
        description=tree_desc,
        root_id=root_id,
        nodes=nodes,
        updated_at=str(root_meta.get("updated_at") or ""),
    )


class TopicTreeStore:
    """Read-only index over one or more exported Alder Topic Tree folders."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = Path(root_dir)

    def load_all(self) -> dict[str, tuple[TopicTree, Path]]:
        trees: dict[str, tuple[TopicTree, Path]] = {}
        if not self.root_dir.exists():
            return trees

        # Case 1: root_dir itself is a single exported bundle
        direct = _load_tree_from_okf_dir(self.root_dir)
        if direct is not None:
            trees[direct.id] = (direct, self.root_dir)

        # Case 2: subdirectories contain exported bundles
        for child in sorted(self.root_dir.iterdir()):
            if child.is_dir() and not child.name.startswith("."):
                loaded = _load_tree_from_okf_dir(child)
                if loaded is not None:
                    trees[loaded.id] = (loaded, child)
        return trees

    def list_topic_trees(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for tree_id, (tree, path) in self.load_all().items():
            open_q = sum(
                1 for n in tree.nodes for q in n.open_questions if q.status == QuestionStatus.OPEN
            )
            results.append(
                {
                    "tree_id": tree_id,
                    "title": tree.title,
                    "description": tree.description,
                    "node_count": len(tree.nodes),
                    "conclusion_count": sum(len(n.conclusions) for n in tree.nodes),
                    "open_question_count": open_q,
                    "source_tools": [t.value for t in tree.all_source_tools()],
                    "updated_at": tree.updated_at,
                    "path": str(path),
                }
            )
        return results

    def get_node_context(self, tree_id: str, node_id: str) -> dict[str, Any]:
        loaded = self.load_all()
        if tree_id not in loaded:
            raise KeyError(f"Topic tree '{tree_id}' not found")
        tree, _ = loaded[tree_id]
        node = tree.get_node(node_id)
        if node is None:
            raise KeyError(f"Node '{node_id}' not found in tree '{tree_id}'")

        ancestors = [{"id": a.id, "title": a.title} for a in tree.ancestors_of(node.id)]
        children = [{"id": c.id, "title": c.title} for c in tree.children_of(node.id)]
        return {
            "tree_id": tree.id,
            "tree_title": tree.title,
            "node_id": node.id,
            "title": node.title,
            "summary": node.summary,
            "anchor": format_node_anchor(node.id, tree.id),
            "pinned": node.pinned,
            "status": node.status.value,
            "source_tools": [t.value for t in node.source_tools],
            "ancestors": ancestors,
            "children": children,
            "conclusions": [c.to_dict() for c in node.conclusions],
            "decision_rationales": [r.to_dict() for r in node.decision_rationales],
            "open_questions": [q.to_dict() for q in node.open_questions],
            "provenance": [p.to_dict() for p in node.provenance],
        }

    def search_conclusions(
        self,
        query: str,
        *,
        tree_id: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        q = (query or "").strip().lower()
        if not q:
            return []
        terms = [tok for tok in re.split(r"\s+", q) if tok]

        def _score(text: str) -> int:
            low = text.lower()
            score = 0
            if q in low:
                score += 10
            for term in terms:
                if term in low:
                    score += 3
            return score

        hits: list[tuple[int, dict[str, Any]]] = []
        for tid, (tree, _) in self.load_all().items():
            if tree_id and tid != tree_id:
                continue
            for node in tree.nodes:
                anchor = format_node_anchor(node.id, tree.id)
                for c in node.conclusions:
                    sc = _score(f"{node.title} {c.text}")
                    if sc > 0:
                        hits.append(
                            (
                                sc,
                                {
                                    "match_type": "conclusion",
                                    "score": sc,
                                    "tree_id": tree.id,
                                    "tree_title": tree.title,
                                    "node_id": node.id,
                                    "node_title": node.title,
                                    "anchor": anchor,
                                    "text": c.text,
                                    "confidence": c.confidence.value,
                                },
                            )
                        )
                for r in node.decision_rationales:
                    sc = _score(f"{node.title} {r.decision} {r.rationale}")
                    if sc > 0:
                        hits.append(
                            (
                                sc,
                                {
                                    "match_type": "decision_rationale",
                                    "score": sc,
                                    "tree_id": tree.id,
                                    "tree_title": tree.title,
                                    "node_id": node.id,
                                    "node_title": node.title,
                                    "anchor": anchor,
                                    "text": f"{r.decision} — {r.rationale}",
                                },
                            )
                        )
                for oq in node.open_questions:
                    sc = _score(f"{node.title} {oq.question} {oq.resolution or ''}")
                    if sc > 0:
                        hits.append(
                            (
                                sc,
                                {
                                    "match_type": "open_question",
                                    "score": sc,
                                    "tree_id": tree.id,
                                    "tree_title": tree.title,
                                    "node_id": node.id,
                                    "node_title": node.title,
                                    "anchor": anchor,
                                    "text": oq.question,
                                    "status": oq.status.value,
                                    "resolution": oq.resolution,
                                },
                            )
                        )

        hits.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in hits[: max(1, limit)]]

    def get_open_questions(
        self,
        *,
        tree_id: str | None = None,
        include_resolved: bool = False,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for tid, (tree, _) in self.load_all().items():
            if tree_id and tid != tree_id:
                continue
            for node in tree.nodes:
                for q in node.open_questions:
                    if not include_resolved and q.status != QuestionStatus.OPEN:
                        continue
                    out.append(
                        {
                            "tree_id": tree.id,
                            "tree_title": tree.title,
                            "node_id": node.id,
                            "node_title": node.title,
                            "anchor": format_node_anchor(node.id, tree.id),
                            "question_id": q.id,
                            "question": q.question,
                            "status": q.status.value,
                            "resolution": q.resolution,
                        }
                    )
        return out


TOOLS_MANIFEST: list[dict[str, Any]] = [
    {
        "name": "list_topic_trees",
        "description": "List all exported Alder Topic Trees in the configured local directory.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_node_context",
        "description": "Retrieve distilled conclusions, decision rationales, open questions, provenance, and Node Anchor for a specific TopicNode.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tree_id": {"type": "string", "description": "TopicTree identifier."},
                "node_id": {"type": "string", "description": "TopicNode identifier."},
            },
            "required": ["tree_id", "node_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_conclusions",
        "description": "Search distilled conclusions, decision rationales, and open questions across local Alder Topic Trees (supports EN and CJK).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords or phrase."},
                "tree_id": {"type": "string", "description": "Optional TopicTree ID filter."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_open_questions",
        "description": "List open (or resolved) questions across local Alder Topic Trees with their Node Anchors.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tree_id": {"type": "string", "description": "Optional TopicTree ID filter."},
                "include_resolved": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
]


class AlderMCPServer:
    """Zero-dependency JSON-RPC 2.0 MCP server handler."""

    def __init__(self, root_dir: Path) -> None:
        self.store = TopicTreeStore(root_dir)

    def handle_request(self, request: dict[str, Any]) -> dict[str, Any] | None:
        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}

        # Notifications have no `id` and expect no response
        if method == "notifications/initialized" or (req_id is None and str(method).startswith("notifications/")):
            return None

        if method == "initialize":
            client_ver = params.get("protocolVersion") or PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": client_ver,
                    "capabilities": {
                        "tools": {},
                        "resources": {},
                    },
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": SERVER_VERSION,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": TOOLS_MANIFEST},
            }

        if method == "tools/call":
            return self._handle_tool_call(req_id, params)

        if method == "resources/list":
            resources = []
            for tid, (tree, _) in self.store.load_all().items():
                resources.append(
                    {
                        "uri": f"alder://trees/{tid}",
                        "name": tree.title,
                        "description": tree.description or f"Alder Topic Tree ({len(tree.nodes)} nodes)",
                        "mimeType": "text/markdown",
                    }
                )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"resources": resources},
            }

        if method == "resources/read":
            uri = str(params.get("uri") or "")
            if not uri.startswith("alder://trees/"):
                return self._error(req_id, -32602, f"Unknown resource URI: {uri}")
            tid = uri.removeprefix("alder://trees/")
            loaded = self.store.load_all()
            if tid not in loaded:
                return self._error(req_id, -32602, f"Topic tree not found: {tid}")
            tree, path = loaded[tid]
            idx_path = path / "index.md"
            content_text = (
                idx_path.read_text(encoding="utf-8")
                if idx_path.is_file()
                else json.dumps(tree.to_dict(), indent=2, ensure_ascii=False)
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "text/markdown" if idx_path.is_file() else "application/json",
                            "text": content_text,
                        }
                    ]
                },
            }

        return self._error(req_id, -32601, f"Method not found: {method}")

    def _handle_tool_call(self, req_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "list_topic_trees":
                payload: Any = self.store.list_topic_trees()
            elif name == "get_node_context":
                payload = self.store.get_node_context(
                    tree_id=str(args["tree_id"]),
                    node_id=str(args["node_id"]),
                )
            elif name == "search_conclusions":
                payload = self.store.search_conclusions(
                    query=str(args["query"]),
                    tree_id=args.get("tree_id"),
                    limit=int(args.get("limit", 10)),
                )
            elif name == "get_open_questions":
                payload = self.store.get_open_questions(
                    tree_id=args.get("tree_id"),
                    include_resolved=bool(args.get("include_resolved", False)),
                )
            else:
                return self._error(req_id, -32602, f"Unknown tool: {name}")

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(payload, indent=2, ensure_ascii=False),
                        }
                    ],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    @staticmethod
    def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": code, "message": message},
        }


def run_stdio_server(
    root_dir: Path,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> None:
    """Serve newline-delimited JSON-RPC 2.0 MCP messages over stdin/stdout."""
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout
    server = AlderMCPServer(root_dir)

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            err = AlderMCPServer._error(None, -32700, f"Parse error: {exc}")
            out_stream.write(json.dumps(err, ensure_ascii=False) + "\n")
            out_stream.flush()
            continue

        if not isinstance(req, dict):
            err = AlderMCPServer._error(None, -32600, "Invalid Request: expected JSON object")
            out_stream.write(json.dumps(err, ensure_ascii=False) + "\n")
            out_stream.flush()
            continue

        resp = server.handle_request(req)
        if resp is not None:
            out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out_stream.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="alder-mcp",
        description="Run Alder's local stdio MCP server over exported Topic Tree folders.",
    )
    parser.add_argument(
        "--dir",
        required=True,
        help="Path to an exported Alder OKF bundle or directory containing multiple bundles.",
    )
    args = parser.parse_args(argv)
    run_stdio_server(Path(args.dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
