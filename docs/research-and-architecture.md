# Alder — Research Findings & Public Architecture Boundaries

This document captures the Step 0 research that defines Alder's public open-plumbing specification (`alder`, MIT).

## 1. Design Lessons from Existing Ecosystems

### 1.1 Chat-to-Tree Canvas Extensions
Single-tool browser extensions (e.g., KnowledgeFlow, KnowTree, ChatTree) prove that spatial tree views restore mental context dramatically faster than scrolling long linear threads. However, browser-extension-only approaches hit four structural ceilings:
1. **Chat history pollution:** Injecting organizing prompts into active chat threads corrupts thread context and burns user message caps.
2. **Context-window cutoff:** Full-conversation summarization breaks down over multi-week learning projects.
3. **Full-tree regeneration:** Rewriting the entire tree on every sync destroys user curation and creates duplicate sibling drift.
4. **Single-vendor DOM fragility:** ChatGPT-web-only scrapers break frequently and omit Claude, Perplexity, Claude Code, Codex CLI, and Cursor.

Alder eliminates all four by treating ingestion as read-only plumbing (`alder`), synthesizing out-of-band with typed incremental patches + Pin/Lock + Undo (`alder-core`), and exporting to vendor-neutral local files (`alder`).

### 1.2 Open Knowledge Format (`okf.md` v0.3)
Alder's Markdown export conforms strictly to OKF v0.3 conventions so exported bundles open natively in OpenKnowledge, Obsidian, and coding agents:
- Every topic document carries YAML frontmatter with mandatory `type: topic` plus OKF v0.3 provenance/lifecycle keys (`sources`, `generated`, `status`, `tags`, `timestamp`) and custom `alder_*` extension keys.
- Only the **bundle root `index.md`** carries YAML frontmatter (declaring `okf_version: "0.3"`). Any subdirectory `index.md` omits frontmatter.
- `log.md` omits concept frontmatter and records chronological updates under ISO 8601 date headings (`## YYYY-MM-DD`).

### 1.3 JSON Canvas 1.0 (`jsoncanvas.org`)
Alder's `.canvas` export conforms to JSON Canvas 1.0 (`nodes` + `edges`):
- Supports both **Vault File Mode** (`type: "file"` pointing to `topics/<slug>.md` alongside the OKF bundle) and **Standalone Text Mode** (`type: "text"` embedding distilled Markdown cards).
- Assigns deterministic non-overlapping `(x, y, width, height)` coordinates in hierarchical tree layout with directional `edges` (`fromSide`/`toSide`/`toEnd`).

### 1.4 Source Transcript Schemas (Verified v0.1 Scope)
- **ChatGPT `conversations.json`:** DAG `mapping` dictionary keyed by node UUID + `current_node` leaf pointer.
- **Claude `conversations.json`:** Linear `chat_messages[]` with typed `content[]` blocks (`text`, `thinking`, `tool_use`, `tool_result`) and `files[]`.
- **Claude Code (`~/.claude/projects/<project>/*.jsonl`):** DAG via `uuid`/`parentUuid`; assistant `tool_use` and user-wrapped `tool_result` blocks account for the majority of raw bytes and must be noise-filtered.
- **Codex CLI (`~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`):** Envelope `{ timestamp, type, payload }` (`session_meta`, `turn_context`, `event_msg`, `response_item`, `token_usage_record`).
- **Cursor (`~/.cursor/projects/<slug>/agent-transcripts/**/<uuid>.jsonl`):** JSONL message blocks only; timestamps fall back to file `mtime`. Live `state.vscdb` reads are explicitly prohibited in v0.1.
- **Perplexity / Markdown Paste:** Conversational Markdown with citation markers (`[1]`, `Sources:`), EN/CJK speaker markers, and optional Alder Node Anchors.

## 2. Strict Two-Repo Split

- **`alder` (Public, MIT):** Open format schemas, stateless parsers & CLI noise filter, deterministic one-way OKF & JSON Canvas 1.0 exporters, Node Anchor helpers, local `stdio` MCP server.
- **`alder-core` (Private, Commercial):** SQLite + FTS5 vault, Incremental Tree-Patch Synthesis Engine (FTS5 candidate retrieval, 5 typed patch ops, anti-duplicate clustering prompts, EN/CJK dynamic token budgeting, Undo/Pin/Merge), interactive Topic-Tree Canvas (`@xyflow/react` [MIT] + unmodified `elkjs` [EPL-2.0 with attribution]), native desktop shell.
