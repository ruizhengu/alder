# Alder v0.1 Format Specification

This document defines the canonical data contracts implemented in `alder` (MIT):
1. **Canonical Topic Tree (`alder.topic_tree.v0.1`)** — [`spec/topic-tree.schema.json`](../spec/topic-tree.schema.json)
2. **Incremental Tree-Patch Contract (`alder.tree_patch.v0.1`)** — [`spec/tree-patch.schema.json`](../spec/tree-patch.schema.json)
3. **Closed-Loop Node Anchor Format**
4. **EN/CJK Token Estimation Rules**
5. **Deterministic OKF v0.3 & JSON Canvas 1.0 Export Mapping**

---

## 1. Canonical Topic Tree (`alder.topic_tree.v0.1`)

A `TopicTree` is a rooted, acyclic hierarchy of `TopicNode` objects representing distilled knowledge synthesized across one or more AI tools.

### Structural Invariants
- `schema_version` MUST equal `"0.1"`.
- Every `TopicNode.id` MUST be unique within `nodes`.
- `root_id` MUST reference an existing node whose `parent_id` is `null`.
- Every non-root node MUST have a non-null `parent_id` pointing to an existing node in `nodes`, and parent links MUST be acyclic (no cycles, no disconnected subtrees).
- Every `provenance_ids` reference on a `Conclusion`, `DecisionRationale`, or `OpenQuestion` SHOULD point to an existing `ProvenanceRef.id` on the same node.

### Node Fields
- `title` & `summary`: Concise human-browsable label and synthesis overview.
- `conclusions[]`: Distilled factual or architectural takeaways with `confidence` (`high` | `medium` | `low`) and turn-level `provenance_ids`.
- `decision_rationales[]`: Explicit decisions, *why* they were made, and `alternatives_rejected[]`.
- `open_questions[]`: Unresolved or resolved questions (`status`: `open` | `resolved`, optional `resolution` & `resolved_at`).
- `source_tools[]`: Deduplicated list of contributing tools (`chatgpt`, `claude`, `perplexity`, `claude_code`, `codex`, `cursor`, `markdown`, `unknown`).
- `provenance[]`: Exact turn pointers (`source_tool`, `conversation_id`, `conversation_title`, `turn_id`, `turn_index`, `role`, `timestamp`, `excerpt`, optional `source_uri`).
- `pinned`: Boolean lock. When `true`, automated incremental patches MUST NOT overwrite or delete the node's conclusions unless explicitly overridden by a user action (`force: true`).

---

## 2. Incremental Tree-Patch Contract (`alder.tree_patch.v0.1`)

Synthesis engines mutate a `TopicTree` exclusively via batches of **5 typed patch operations** rather than regenerating the entire tree:

| Operation | Required Target | Semantics |
|---|---|---|
| `ADD_NODE` | `parent_id`, `title` | Creates a new child node under `parent_id` with initial summary, conclusions, rationales, open questions, and provenance. |
| `UPDATE_CONCLUSION` | `node_id`, `text` | Adds a new conclusion or updates an existing `conclusion_id` on `node_id`. Respects `pinned` protection unless `force: true`. |
| `ADD_OPEN_QUESTION` | `node_id`, `question` | Adds an unresolved open question to `node_id` with optional provenance. |
| `RESOLVE_QUESTION` | `node_id`, `question_id`, `resolution` | Marks `question_id` as `resolved`, records `resolution`, and optionally promotes the answer into `conclusions` (`add_as_conclusion: true`). |
| `ATTACH_PROVENANCE` | `node_id`, `provenance` | Attaches additional turn provenance (and optionally a `decision_rationale`) to an existing node without spawning a duplicate sibling. |

---

## 3. Closed-Loop Node Anchor Format

To let follow-up conversations in external AI tools re-attach cleanly under the right Topic Tree branch on subsequent ingestion, Alder embeds a lightweight inline anchor token:

```text
[alder:node=<tree_id>/<node_id>]
```

A short form `[alder:node=<node_id>]` is also accepted when the tree context is already known. Parsers extract all anchors found in user prompts and attach them to the parsed `Conversation` metadata.

---

## 4. EN/CJK Dynamic Token Budgeting

On-device models such as Apple `FoundationModels` enforce a strict 4,096-token total context window where CJK characters consume roughly **1 token per character** (versus ~3.5–4 characters per token for Latin text).

`alder.schema.estimate_tokens(text)` meters mixed EN/CJK text conservatively:
- CJK characters (Han ideographs, Hiragana, Katakana, Hangul, CJK punctuation): `1.0` token per character.
- Non-CJK characters: `1 / 3.5` tokens per character (rounded up).

---

## 5. One-Way Export Mapping

### OKF v0.3 Bundle Layout
```text
<export_dir>/
  index.md                 # Root index WITH YAML frontmatter (okf_version: "0.3")
  log.md                   # Chronological ISO 8601 change log (NO concept frontmatter)
  <tree-slug>.canvas       # JSON Canvas 1.0 file linking to topics/*.md
  topics/
    <node-slug>-<id>.md    # One file per TopicNode (mandatory `type: topic` frontmatter)
```

### JSON Canvas 1.0 Mapping
- Each `TopicNode` becomes a JSON Canvas node (`type: "file"` referencing `topics/<filename>.md` in vault mode, or `type: "text"` in standalone mode).
- Parent → child links become JSON Canvas edges with `fromSide: "bottom"`, `toSide: "top"` (or `"right"`/`"left"` in horizontal layout) and `toEnd: "arrow"`.
- Node colors map cleanly to JSON Canvas preset colors (`"1"`–`"6"`) based on node status / open-question presence (`pinned` / `verified` / `open_questions` / `root`).
