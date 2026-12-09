# Aurena.at MCP Server (`aurena-mcp`)

Read-only Model Context Protocol (MCP) server in Python for querying **aurena.at** auctions, lots, live bids, PDF catalogs (`Auktionskatalog.pdf`), tax/buyer's premium cost estimates, and direct MIME-typed lot images, bundled with a SEP-2640 Agent Skill (`skills/aurena-auctions/SKILL.md`).

## Features

- **Latest Standards**: Built on `fastmcp >= 4.2.8` and `mcp >= 2.3.0` with `ToolAnnotations(readOnlyHint=True)`, Streamable HTTP (`/mcp`) and `stdio` transports, and `SkillsDirectoryProvider` (`skill://aurena-auctions/SKILL.md`).
- **Direct Image Viewing**: `get_lot_images` and `get_auction_images` return native MCP `ImageContent` blocks (`image/jpeg`, `image/png`) directly alongside full S3 URLs.
- **Model-Friendly & Optional Extra Details**: Clean summaries by default with `include_extra_details=True` for descriptions, `Auktionskatalog.pdf` URLs, inspection/pickup dates, bidding steps, and tax/fee category IDs.

## Quickstart

```bash
cd mcp_server
uv sync
# Run over stdio (Claude Desktop / Cursor / VS Code)
uv run aurena-mcp
# Or run over Streamable HTTP
uv run aurena-mcp --transport streamable-http --host 127.0.0.1 --port 8765
```
