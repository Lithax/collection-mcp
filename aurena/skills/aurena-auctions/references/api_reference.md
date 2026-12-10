# Aurena.at API & Field Reference

The Aurena MCP server wraps Aurena's read-only facade at `https://webplatform-facade.cluster.prod.aurena.services/api/v1/package/<package_id>` with header `aurena-auction-room: www.aurena.at`.

## Province Codes
- `VIE`: Wien (Vienna)
- `NOE`: Niederösterreich (Lower Austria)
- `OOE`: Oberösterreich (Upper Austria)
- `STMK`: Steiermark (Styria)
- `KTN`: Kärnten (Carinthia)
- `SBG`: Salzburg
- `TIR`: Tirol (Tyrol)
- `VBG`: Vorarlberg
- `BGL`: Burgenland
- `SHIP`: Versand (Shipping available)
- `GER`: Deutschland (Germany)
- `SWZ`: Schweiz (Switzerland)

## Auction Status Codes (`statusId`)
- `3`: `UPCOMING` (`PUBLISHED`)
- `4`: `PAUSED`
- `5`: `WITHDRAWN`
- `6`: `ENDING_SOON` (`PUBLISHED_ENDING`)
- `7`: `COMPLETED_PUBLIC` (`PUBLISHED_COMPLETED`)
- `8`: `OPEN_FOR_BIDS` (`PUBLISHED_OPEN_FOR_BIDS`)
- `9`: `COMPLETED`

## Canonical Web URLs
- Lot page: `https://www.aurena.at/posten/{lot_id}/{slug}`
- Auction page: `https://www.aurena.at/auktion/{auction_id}/{slug}`
- Search page: `https://www.aurena.at/suche?keywords=...&a=...&c=...&b=...&p=...`

## Upstream Search Behaviour (measured Dec 2026)
- A word matches whole index tokens only, case-insensitively: `NUC` does not find `NUC7i3BNH`, `nuc7` finds nothing, and `*` is ignored.
- Whitespace-separated words are ANDed (`Mini PC` = 69 lots). `-`, `/`, `+` and `,` inside a word split it into tokens that are ORed (`Mini-PC` = 832 lots). `_` and `.` do not split.
- A leading `-` is not an exclusion: it adds the word.
- The `filter.auctions` facet of a search response lists every auction ID with matches (not capped); `exclude_auction_ids` is resolved from it, because the upstream only accepts an include list.
- The MCP server normalises all of this in `aurena_mcp/search.py` (see the README's search syntax).
