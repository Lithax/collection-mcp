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
