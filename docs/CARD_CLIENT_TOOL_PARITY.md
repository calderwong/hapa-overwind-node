# Universal Card client and agent-tool parity

All non-server surfaces call the authenticated Overwind HTTP API through the same operation model. They do not open app-local stores or implement a second truth path.

- Python SDK: `hapa_overwind.card_client.HapaCardClient`
- CLI: `python3 -m hapa_overwind card-get|card-search|card-history|card-comments|card-lineage|card-mutate|card-admin-status|card-admin-repair`
- Browser UI: the Universal Hapa Card Console on `/dashboard`, backed by `admin_panel/hapa-card-console.js`
- Agent tools: `hapa_overwind.agent_tools`, exposing get, search, history, comments, lineage, mutation, admin status, and admin repair
- MCP: `python3 -m hapa_overwind card-mcp-serve`, a stdio server exposing the same agent tools

Reads preserve the API response verbatim, including Card ID, revision, event ID/document, lineage, as-of/origin/projection watermarks, consistency state, and serving backend. Mutations preserve durable event/revision/watermark acknowledgements.

Tombstone, restore, comment moderation, relationship tombstone, and admin repair require explicit `confirm=true` (or CLI `--confirm`). Admin calls additionally send the scoped admin authorization header. Read diagnostics remain non-interactive and JSON-scriptable.

Run `python3 scripts/test_card_client_parity.py` to execute the same golden get and lineage scenario through direct API, SDK, CLI, browser client, agent tool, and MCP, plus destructive-confirmation and dashboard-contract checks.
