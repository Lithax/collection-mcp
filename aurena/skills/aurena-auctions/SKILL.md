---
name: aurena-auctions
description: >-
  Read-only playbook for searching, inspecting, and evaluating industrial,
  commercial, and insolvency auction lots on aurena.at using the Aurena MCP
  server. Use when helping users find auction items, inspect lot photos
  directly, verify live bid counts, locate Auktionskatalog PDFs, or estimate
  total gross cost including buyer's premium and VAT.
---

# Aurena.at Auction Research Playbook

This skill teaches you how to query **aurena.at** cleanly using the read-only Aurena MCP tools. Never guess prices, auction end times, or physical condition—always verify via tool calls and inspect photos directly.

## 1. Core Principles

- **Read-Only Access**: All tools query public auction data only. You cannot place bids or modify watchlists.
- **Net vs. Gross Pricing**: All prices returned by Aurena (`starting_price_eur`, `current_highest_bid_eur`, `bids`) are **net hammer prices** in EUR. Final cost always includes buyer's premium (`Auktionsgebühr`, typically 18%–22%) plus applicable VAT (`USt.`, usually 20%, or 0% on the hammer under `§24 UStG` differential taxation). Always use `calculate_total_cost` or read `cost_estimate` from `get_lot_details` before quoting a final landed price.
- **Pickup vs. Shipping**: Most Aurena lots require self-pickup and disassembly (`Selbstabholung`). Only lots with `shipping_available: true` (`tca == "EU_S"`) or auctions in province `SHIP` offer shipping.

## 2. Recommended Workflows

### A. Searching for Lots
1. If you need category IDs, brand IDs, or Austrian province codes (`VIE`, `NOE`, `OOE`, `STMK`, `KTN`, `SBG`, `TIR`, `VBG`, `BGL`, `SHIP`), call `list_categories_and_brands` first.
2. Call `search_lots` with `query`, optional filters (`provinces`, `category_ids`, `auction_ids`, `brand_ids`), and `sort` (`END_TIME`, `PRICE`, `BID_COUNT`, `LOT_SEQUENCE`).
3. Keep `include_extra_details=false` during broad searches to save context tokens. Pass `include_extra_details=true` when the user wants full descriptions, all image URLs, or tax/fee codes.

### B. Inspecting a Specific Lot & Viewing Photos Directly
1. Call `get_lot_details` with `[lot_id]` to retrieve live bid state, end time, full description, parent auction metadata, `Auktionskatalog.pdf` links, and cost breakdown.
2. Call `get_lot_images(lot_id=...)` whenever physical condition, completeness, nameplate/serial labels, or visual defects matter. This returns native MIME-typed images (`image/jpeg` / `image/png`) directly in your context—no external fetching required—alongside the exact image URLs.
3. Call `get_lot_bid_history(lot_id=...)` to check bidding velocity and recent increments.

### C. Browsing Auctions & Downloading Catalogs
1. Call `list_auctions(status="live")` (or `"open"`, `"ending"`, `"upcoming"`, `"completed"`) to discover auctions.
2. Pass `include_extra_details=true` on `list_auctions` or call `get_auction_details(auction_id=...)` when the user needs:
   - `Auktionskatalog.pdf` / `Auction catalog.pdf` URLs (`documents`)
   - Inspection dates (`Besichtigung`) and pickup windows (`Abholung`)
   - Exact warehouse address, coordinates, contact phone/email, and bidding step increments (`bidding_steps`)
3. Call `get_auction_images(auction_id=...)` to visually preview an auction's banner/highlight photos directly.

## 3. Sharing Links With the User

Always provide clickable canonical `aurena.at` links (`web_url`) and `documents` URLs (such as `Auktionskatalog.pdf`) from tool responses so the user can open the lot, inspect the PDF catalog, or bid directly on `aurena.at`.

For complete endpoint IDs, province codes, and field mappings, see `references/api_reference.md`.
