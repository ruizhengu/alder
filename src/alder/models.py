"""Canonical v0.1 domain models for Alder Topic Trees and Incremental Patches."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Iterator

SCHEMA_VERSION = "0.1"


def utc_now_iso() -> str:
    """Return an ISO 8601 UTC timestamp with Z suffix."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class SourceTool(StrEnum):
    CHATGPT = "chatgpt"
    CLAUDE = "claude"
    PERPLEXITY = "perplexity"
    CLAUDE_CODE = "claude_code"
    CODEX = "codex"
    CURSOR = "cursor"
    ANTIGRAVITY = "antigravity"
    MARKDOWN = "markdown"
    UNKNOWN = "unknown"

    @classmethod
    def coerce(cls, value: str | None) -> "SourceTool":
        if not value:
            return cls.UNKNOWN
        normalized = value.strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "openai": cls.CHATGPT,
            "gpt": cls.CHATGPT,
            "claude.ai": cls.CLAUDE,
            "claude_web": cls.CLAUDE,
            "claude_cli": cls.CLAUDE_CODE,
            "codex_cli": cls.CODEX,
            "cursor_agent": cls.CURSOR,
            "agy": cls.ANTIGRAVITY,
            "google_antigravity": cls.ANTIGRAVITY,
            "md": cls.MARKDOWN,
            "paste": cls.MARKDOWN,
        }
        if normalized in aliases:
            return aliases[normalized]
        try:
            return cls(normalized)
        except ValueError:
            return cls.UNKNOWN


class ConfidenceLevel(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class NodeStatus(StrEnum):
    ACTIVE = "active"
    DRAFT = "draft"
    VERIFIED = "verified"
    ARCHIVED = "archived"


class QuestionStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


class PatchOpType(StrEnum):
    ADD_NODE = "ADD_NODE"
    UPDATE_CONCLUSION = "UPDATE_CONCLUSION"
    ADD_OPEN_QUESTION = "ADD_OPEN_QUESTION"
    RESOLVE_QUESTION = "RESOLVE_QUESTION"
    ATTACH_PROVENANCE = "ATTACH_PROVENANCE"


@dataclass(slots=True)
class ProvenanceRef:
    id: str
    source_tool: SourceTool
    conversation_id: str
    turn_id: str
    role: str
    excerpt: str
    conversation_title: str = ""
    turn_index: int = 0
    timestamp: str | None = None
    source_uri: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source_tool": self.source_tool.value,
            "conversation_id": self.conversation_id,
            "conversation_title": self.conversation_title,
            "turn_id": self.turn_id,
            "turn_index": self.turn_index,
            "role": self.role,
            "timestamp": self.timestamp,
            "excerpt": self.excerpt,
            "source_uri": self.source_uri,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProvenanceRef":
        return cls(
            id=str(data["id"]),
            source_tool=SourceTool.coerce(data.get("source_tool")),
            conversation_id=str(data["conversation_id"]),
            conversation_title=str(data.get("conversation_title", "")),
            turn_id=str(data["turn_id"]),
            turn_index=int(data.get("turn_index", 0)),
            role=str(data.get("role", "assistant")),
            timestamp=data.get("timestamp"),
            excerpt=str(data.get("excerpt", "")),
            source_uri=data.get("source_uri"),
        )


@dataclass(slots=True)
class Conclusion:
    id: str
    text: str
    confidence: ConfidenceLevel = ConfidenceLevel.MEDIUM
    provenance_ids: list[str] = field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "confidence": self.confidence.value,
            "provenance_ids": list(self.provenance_ids),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Conclusion":
        return cls(
            id=str(data["id"]),
            text=str(data["text"]),
            confidence=ConfidenceLevel(data.get("confidence", "medium")),
            provenance_ids=[str(pid) for pid in data.get("provenance_ids", [])],
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
        )


@dataclass(slots=True)
class DecisionRationale:
    id: str
    decision: str
    rationale: str
    alternatives_rejected: list[str] = field(default_factory=list)
    provenance_ids: list[str] = field(default_factory=list)
    created_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "decision": self.decision,
            "rationale": self.rationale,
            "alternatives_rejected": list(self.alternatives_rejected),
            "provenance_ids": list(self.provenance_ids),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DecisionRationale":
        return cls(
            id=str(data["id"]),
            decision=str(data["decision"]),
            rationale=str(data["rationale"]),
            alternatives_rejected=[str(a) for a in data.get("alternatives_rejected", [])],
            provenance_ids=[str(pid) for pid in data.get("provenance_ids", [])],
            created_at=data.get("created_at"),
        )


@dataclass(slots=True)
class OpenQuestion:
    id: str
    question: str
    status: QuestionStatus = QuestionStatus.OPEN
    resolution: str | None = None
    provenance_ids: list[str] = field(default_factory=list)
    created_at: str | None = None
    resolved_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "question": self.question,
            "status": self.status.value,
            "resolution": self.resolution,
            "provenance_ids": list(self.provenance_ids),
            "created_at": self.created_at,
            "resolved_at": self.resolved_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OpenQuestion":
        return cls(
            id=str(data["id"]),
            question=str(data["question"]),
            status=QuestionStatus(data.get("status", "open")),
            resolution=data.get("resolution"),
            provenance_ids=[str(pid) for pid in data.get("provenance_ids", [])],
            created_at=data.get("created_at"),
            resolved_at=data.get("resolved_at"),
        )


@dataclass(slots=True)
class TopicNode:
    id: str
    parent_id: str | None
    title: str
    summary: str = ""
    conclusions: list[Conclusion] = field(default_factory=list)
    decision_rationales: list[DecisionRationale] = field(default_factory=list)
    open_questions: list[OpenQuestion] = field(default_factory=list)
    source_tools: list[SourceTool] = field(default_factory=list)
    provenance: list[ProvenanceRef] = field(default_factory=list)
    pinned: bool = False
    status: NodeStatus = NodeStatus.ACTIVE
    tags: list[str] = field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "parent_id": self.parent_id,
            "title": self.title,
            "summary": self.summary,
            "conclusions": [c.to_dict() for c in self.conclusions],
            "decision_rationales": [r.to_dict() for r in self.decision_rationales],
            "open_questions": [q.to_dict() for q in self.open_questions],
            "source_tools": [t.value for t in self.source_tools],
            "provenance": [p.to_dict() for p in self.provenance],
            "pinned": self.pinned,
            "status": self.status.value,
            "tags": list(self.tags),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TopicNode":
        tools: list[SourceTool] = []
        for raw_tool in data.get("source_tools", []):
            coerced = SourceTool.coerce(raw_tool)
            if coerced not in tools:
                tools.append(coerced)
        return cls(
            id=str(data["id"]),
            parent_id=data.get("parent_id"),
            title=str(data["title"]),
            summary=str(data.get("summary", "")),
            conclusions=[Conclusion.from_dict(c) for c in data.get("conclusions", [])],
            decision_rationales=[
                DecisionRationale.from_dict(r) for r in data.get("decision_rationales", [])
            ],
            open_questions=[OpenQuestion.from_dict(q) for q in data.get("open_questions", [])],
            source_tools=tools,
            provenance=[ProvenanceRef.from_dict(p) for p in data.get("provenance", [])],
            pinned=bool(data.get("pinned", False)),
            status=NodeStatus(data.get("status", "active")),
            tags=[str(t) for t in data.get("tags", [])],
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
        )


@dataclass(slots=True)
class TopicTree:
    id: str
    title: str
    root_id: str
    nodes: list[TopicNode]
    description: str = ""
    tags: list[str] = field(default_factory=list)
    revision: int = 1
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    schema_version: str = SCHEMA_VERSION

    def node_map(self) -> dict[str, TopicNode]:
        return {node.id: node for node in self.nodes}

    def get_node(self, node_id: str) -> TopicNode | None:
        for node in self.nodes:
            if node.id == node_id:
                return node
        return None

    def children_of(self, node_id: str) -> list[TopicNode]:
        return [node for node in self.nodes if node.parent_id == node_id]

    def ancestors_of(self, node_id: str) -> list[TopicNode]:
        """Return ancestors from root down to the immediate parent."""
        by_id = self.node_map()
        chain: list[TopicNode] = []
        seen: set[str] = {node_id}
        curr = by_id.get(node_id)
        while curr is not None and curr.parent_id is not None:
            if curr.parent_id in seen:
                break
            parent = by_id.get(curr.parent_id)
            if parent is None:
                break
            seen.add(parent.id)
            chain.append(parent)
            curr = parent
        chain.reverse()
        return chain

    def depth_of(self, node_id: str) -> int:
        return len(self.ancestors_of(node_id))

    def walk_preorder(self) -> Iterator[tuple[TopicNode, int]]:
        """Yield (node, depth) in deterministic preorder traversal starting at root."""
        by_id = self.node_map()
        children_map: dict[str | None, list[TopicNode]] = {}
        for node in self.nodes:
            children_map.setdefault(node.parent_id, []).append(node)

        root = by_id.get(self.root_id)
        if root is None:
            return

        visited: set[str] = set()
        stack: list[tuple[TopicNode, int]] = [(root, 0)]
        while stack:
            node, depth = stack.pop()
            if node.id in visited:
                continue
            visited.add(node.id)
            yield node, depth
            for child in reversed(children_map.get(node.id, [])):
                stack.append((child, depth + 1))

    def all_source_tools(self) -> list[SourceTool]:
        seen: list[SourceTool] = []
        for node in self.nodes:
            for tool in node.source_tools:
                if tool not in seen:
                    seen.append(tool)
        return seen

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "root_id": self.root_id,
            "tags": list(self.tags),
            "revision": self.revision,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "nodes": [n.to_dict() for n in self.nodes],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TopicTree":
        return cls(
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
            id=str(data["id"]),
            title=str(data["title"]),
            description=str(data.get("description", "")),
            root_id=str(data["root_id"]),
            tags=[str(t) for t in data.get("tags", [])],
            revision=int(data.get("revision", 1)),
            created_at=str(data.get("created_at") or utc_now_iso()),
            updated_at=str(data.get("updated_at") or utc_now_iso()),
            nodes=[TopicNode.from_dict(n) for n in data.get("nodes", [])],
        )


@dataclass(slots=True)
class TreePatchOp:
    op: PatchOpType
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        out = dict(self.payload)
        out["op"] = self.op.value
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TreePatchOp":
        op = PatchOpType(data["op"])
        payload = {k: v for k, v in data.items() if k != "op"}
        return cls(op=op, payload=payload)


@dataclass(slots=True)
class TreePatchBatch:
    batch_id: str
    tree_id: str
    operations: list[TreePatchOp]
    source_conversation_id: str | None = None
    model: str | None = None
    created_at: str = field(default_factory=utc_now_iso)
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "batch_id": self.batch_id,
            "tree_id": self.tree_id,
            "source_conversation_id": self.source_conversation_id,
            "model": self.model,
            "created_at": self.created_at,
            "operations": [op.to_dict() for op in self.operations],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TreePatchBatch":
        return cls(
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
            batch_id=str(data["batch_id"]),
            tree_id=str(data["tree_id"]),
            source_conversation_id=data.get("source_conversation_id"),
            model=data.get("model"),
            created_at=str(data.get("created_at") or utc_now_iso()),
            operations=[TreePatchOp.from_dict(op) for op in data.get("operations", [])],
        )
