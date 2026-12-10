# Aurena.at MCP Server (`aurena-mcp`)

Read-only Model Context Protocol (MCP) server in Python for querying **aurena.at** auctions, lots, live bids, PDF catalogs (`Auktionskatalog.pdf`), tax/buyer's premium cost estimates, and direct MIME-typed lot images, bundled with a SEP-2640 Agent Skill (`skills/aurena-auctions/SKILL.md`).

## Features

- **Latest Standards**: Built on `fastmcp >= 4.2.8` and `mcp >= 2.3.0` with `ToolAnnotations(readOnlyHint=True)`, Streamable HTTP (`/mcp`) and `stdio` transports, and `SkillsDirectoryProvider` (`skill://aurena-auctions/SKILL.md`).
- **Direct Image Viewing**: `get_lot_images` and `get_auction_images` return native MCP `ImageContent` blocks (`image/jpeg`, `image/png`) directly alongside full S3 URLs.
- **Model-Friendly & Optional Extra Details**: Clean summaries by default with `include_extra_details=True` for descriptions, `Auktionskatalog.pdf` URLs, inspection/pickup dates, bidding steps, and tax/fee category IDs.
- **Forgiving Search**: `search_lots` splits `Mini-PC` into ANDed words, supports partial words (`NUC*`, `*BNH`) and exclusions (`-Wyse`), filters by category name (`category_names`) and can leave auctions out (`exclude_auction_ids`).
- **Lean Output**: lots carry no image URLs unless `include_images=true`, `get_auction_details` returns no lot previews unless `lots_preview=N`, and empty values are dropped.

## Search syntax

aurena.at's own search matches whole words only (`NUC` does not find `NUC7i3BNH`) and treats `Mini-PC` as `Mini OR PC`. `search_lots` corrects that in its single `query` parameter:

| Query | Meaning |
|---|---|
| `Mini PC`, `Mini-PC`, `Mini/PC` | whole words, all required |
| `NUC*`, `*BNH`, `*7i3*` | partial word: starts with / ends with / contains |
| `-Wyse` | leave out lots containing the word |

Partial and excluded words are matched locally (case- and accent-insensitive, title and descriptions) against the lots that the whole-word part of the query returns, so totals and paging stay exact. At most 2,400 candidate lots are scanned; with a bigger pool the search falls back to whole words and explains that in `notice`. Combine partial words with `category_names`, `auction_ids` or `provinces` to keep the pool small. `list_categories_and_brands(query="comput")` looks up categories, brands and provinces by name.

## Quickstart

```bash
cd mcp_server
uv sync
# Run over stdio (Claude Desktop / Cursor / VS Code)
uv run aurena-mcp
# Or run over Streamable HTTP
uv run aurena-mcp --transport streamable-http --host 127.0.0.1 --port 8765
```
