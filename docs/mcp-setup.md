# Alder Local `stdio` MCP Server (`alder-mcp`)

`alder-mcp` exposes your exported Alder Topic Tree folders over local `stdio` JSON-RPC 2.0 so desktop and CLI coding assistants can query distilled conclusions, decision rationales, open questions, and exact provenance without scraping raw chat logs.

> **Scope Note (v0.1):** Local `stdio` MCP works strictly with **local desktop and CLI clients** (Claude Code, Cursor, Codex CLI, Claude Desktop, ChatGPT Desktop). Browser-based web UIs cannot connect to local `stdio` servers (web/mobile access requires a remote HTTPS + OAuth 2.1 bridge, planned for Phase 3).

---

## Exposed Tools

| Tool | Purpose |
|---|---|
| `list_topic_trees` | List exported Topic Trees with node, conclusion, and open-question counts |
| `get_node_context` | Fetch a node's ancestor path, conclusions, decision rationales, open questions, provenance, and Node Anchor |
| `search_conclusions` | Search conclusions, rationales, and open questions across trees (EN + CJK) |
| `get_open_questions` | List unresolved (or resolved) open questions with Node Anchors |

---

## Client Configuration Examples

### Claude Code / Cursor / Claude Desktop (`mcpServers`)
```json
{
  "mcpServers": {
    "alder": {
      "command": "uvx",
      "args": ["--from", "alder", "alder-mcp", "--dir", "/path/to/your/alder-exports"]
    }
  }
}
```

### Local Development Checkout
```json
{
  "mcpServers": {
    "alder": {
      "command": "python3",
      "args": ["-m", "alder.mcp_server", "--dir", "/path/to/your/alder-exports"],
      "env": {
        "PYTHONPATH": "/path/to/alder/src"
      }
    }
  }
}
```
