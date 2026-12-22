# Alder — Open Topic-Tree Format, Parsers & Local MCP Server

> **Transparency & Repo Boundary:** This public repository (`alder`, **MIT License**) contains Alder's open **Topic-Tree format specification**, stateless cross-AI **ingestion parsers & CLI tool-call noise filter**, deterministic one-way **OKF Markdown (`okf.md`) & JSON Canvas 1.0 (`.canvas`) exporters**, closed-loop **Node Anchor** helpers, and local `stdio` **MCP server** (`alder-mcp`).
>
> The **Incremental Tree-Patch Synthesis Engine** and interactive **Visual Topic-Tree Canvas** desktop application live in the private commercial repository (`alder-core`).

---

## Why Alder Exists

When you learn a complex subject or design a system across weeks of conversations in ChatGPT, Claude, Perplexity, Claude Code, Codex CLI, and Cursor, key conclusions, decision rationales, and open questions get buried in linear chat scrollbacks or wiped by CLI log retention policies.

Alder turns messy cross-tool AI conversations into a **human-browsable Semantic Topic Tree** backed by **open local files**:

- **Living Hierarchical Topic Tree:** Every node distills **Conclusions**, **Decision Rationale**, **Open Questions**, **Source Tool pills**, and **Exact Turn Provenance**.
- **Noise-Filtered Cross-Tool Ingestion:** Strips 75–95% of mechanical `tool_use` / `tool_result` / build-log noise from coding agent transcripts before synthesis while preserving architectural decisions and root causes.
- **Closed-Loop Follow-Up Anchors:** Lightweight `[alder:node=<tree_id>/<node_id>]` anchors let you continue a branch in any AI tool and re-attach replies cleanly.
- **Zero Lock-In:** Deterministic one-way export to **Open Knowledge Format (`okf.md` v0.3)** Markdown and **JSON Canvas 1.0** (`.canvas`), opening cleanly in Obsidian, OpenKnowledge, and Claude Code.

---

## What's in This Repository (`alder`, MIT)

| Module | Purpose |
|---|---|
| [`spec/`](spec/) & [`docs/format-spec.md`](docs/format-spec.md) | Canonical v0.1 Topic-Tree JSON Schema (`alder.topic_tree.v0.1`) & 5-op Incremental Tree-Patch Contract (`alder.tree_patch.v0.1`) |
| `alder.models` & `alder.schema` | Typed Python models, structural/acyclic validator, EN/CJK token estimator, Node Anchor parser |
| `alder.parsers` *(PR 2)* | Stateless parsers + CLI tool-call noise filter for ChatGPT, Claude, Claude Code, Codex CLI, Cursor `agent-transcripts`, and Perplexity/Markdown paste |
| `alder.exporters` & `alder.cli` *(PR 3)* | Deterministic one-way OKF v0.3 Markdown + JSON Canvas 1.0 (`.canvas`) exporters and CLI |
| `alder.mcp_server` *(PR 4)* | Local `stdio` MCP server (`alder-mcp`) for Claude Code, Cursor, Codex, and Claude Desktop |

---

## Non-Negotiable Guardrails

1. **Zero Subscription OAuth Hijacking:** Never reads or piggybacks on Claude Pro/Max or Codex subscription OAuth tokens.
2. **Zero Live Cursor `state.vscdb` Parsing:** Reads only `~/.cursor/projects/*/agent-transcripts/*.jsonl` to avoid `SQLITE_BUSY` / corruption on multi-GB live databases.
3. **No Desktop App Disk Scraping:** Web/desktop chat accounts use official `conversations.json` exports (v0.1) or an opt-in loopback MV3 collector (v0.2).
4. **One-Way Open Export:** Local SQLite is the source of truth in the app; Markdown and `.canvas` exports are deterministic and non-destructive.

---

## Development

Requires Python 3.11+ (core plumbing has **zero** external runtime dependencies).

```bash
# Run the test suite
python3 -m unittest discover -s tests -v

# Or with uv
uv run pytest
```

## License

MIT — see [LICENSE](LICENSE).
