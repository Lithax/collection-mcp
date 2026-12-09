"""Aurena.at Read-Only MCP Server built with FastMCP 4.2.8+ and MCP 2.3+."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastmcp import Context, FastMCP
from fastmcp.skills.provider import SkillsDirectoryProvider
from fastmcp.tools import ToolResult
from fastmcp.utilities.types import Image
from mcp.types import TextContent, ToolAnnotations
from pydantic import Field

from .client import AurenaAPIError, AurenaClient
from .models import (
    AUCTION_STATUS_FILTER_MAP,
    PROVINCE_NAMES,
    LanguageCode,
    SortField,
    SortOrder,
    build_search_web_url,
    calculate_lot_cost,
    epoch_ms_to_iso,
    extract_highest_bid,
    format_auction_summary,
    format_lot_summary,
    normalize_aurena_asset_url,
    localize_category_name,
    pick_localized,
)

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

SKILLS_ROOT = Path(__file__).resolve().parent.parent.parent / "skills"

_client: AurenaClient | None = None


def get_client() -> AurenaClient:
    global _client
    if _client is None:
        _client = AurenaClient()
    return _client


@asynccontextmanager
async def _lifespan(_app: FastMCP):
    client = get_client()
    try:
        yield {"client": client}
    finally:
        await client.aclose()
        global _client
        _client = None


providers = [SkillsDirectoryProvider(SKILLS_ROOT)] if SKILLS_ROOT.exists() else []

mcp = FastMCP(
    name="aurena-at",
    version="0.1.0",
    instructions=(
        "Read-only MCP server for querying auctions, lots, live bids, catalogs, "
        "and direct MIME-typed images on aurena.at. "
        "Load the 'aurena-auctions' skill (skill://aurena-auctions/SKILL.md) for "
        "Austrian auction pricing rules (net hammer vs. buyer's premium + VAT) and "
        "recommended multi-step inspection workflows."
    ),
    providers=providers,
    lifespan=_lifespan,
)


async def _get_lookup_maps(
    client: AurenaClient, language: str = "de_DE"
) -> tuple[dict[int, str], dict[int, str], dict[int, str]]:
    cat_brand, auctions = await asyncio.gather(
        client.get_categories_and_brands(language),
        client.get_active_auctions(),
    )
    categories_map = {
        int(c["id"]): localize_category_name(int(c["id"]), pick_localized(c.get("names"), language), language)
        for c in cat_brand.get("categories", [])
        if "id" in c
    }
    brands_map = {
        int(b["id"]): pick_localized(b.get("names"), language)
        for b in cat_brand.get("brands", [])
        if "id" in b
    }
    auction_titles = {
        int(a["auctionId"]): pick_localized(a.get("langData", {}).get("titles"), language)
        for a in auctions
        if "auctionId" in a
    }
    return categories_map, brands_map, auction_titles


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def search_lots(
    query: Annotated[str | None, Field(description="Free-text keyword search (German or English, e.g. 'Drehbank', 'Acer', 'Stapler').")] = None,
    auction_ids: Annotated[list[int] | None, Field(description="Filter to specific auction IDs.")] = None,
    category_ids: Annotated[list[int] | None, Field(description="Filter by category IDs (discover via list_categories_and_brands).")] = None,
    brand_ids: Annotated[list[int] | None, Field(description="Filter by brand IDs (discover via list_categories_and_brands).")] = None,
    provinces: Annotated[list[str] | None, Field(description="Austrian province or shipping codes: VIE, NOE, OOE, STMK, KTN, SBG, TIR, VBG, BGL, SHIP, GER, SWZ.")] = None,
    sort: Annotated[SortField | None, Field(description="Sort field: END_TIME, PRICE, BID_COUNT, or LOT_SEQUENCE.")] = None,
    sort_order: Annotated[SortOrder, Field(description="Sort direction: ASC or DESC.")] = "ASC",
    offset: Annotated[int, Field(ge=0, description="Pagination offset.")] = 0,
    limit: Annotated[int, Field(ge=1, le=96, description="Maximum lots to return (1-96).")] = 20,
    language: Annotated[LanguageCode, Field(description="Response language: de_DE or en_US.")] = "de_DE",
    include_extra_details: Annotated[bool, Field(description="Include full descriptions, all image URLs, documents, and tax/fee category IDs.")] = False,
) -> dict[str, Any]:
    """Search and filter active auction lots on aurena.at with facets and model-friendly summaries."""
    client = get_client()
    search_res, (categories_map, brands_map, auction_titles) = await asyncio.gather(
        client.search_lots(
            query=query,
            auction_ids=auction_ids,
            category_ids=category_ids,
            brand_ids=brand_ids,
            provinces=provinces,
            sort=sort,
            sort_order=sort_order,
            offset=offset,
            limit=limit,
            language=language,
        ),
        _get_lookup_maps(client, language),
    )

    items = [
        format_lot_summary(
            item,
            language=language,
            categories_map=categories_map,
            brands_map=brands_map,
            auction_title=auction_titles.get(int(item.get("aid") or 0)),
            include_extra_details=include_extra_details,
        )
        for item in search_res.get("items", [])
    ]

    raw_filter = search_res.get("filter") or {}
    facets = {
        "matching_auctions": [
            {"auction_id": aid, "title": auction_titles.get(aid)}
            for aid in (raw_filter.get("auctions") or [])[:20]
        ],
        "provinces": raw_filter.get("provinces") or [],
        "brands": [
            {
                "id": b.get("id"),
                "name": pick_localized(b.get("names"), language),
                "lots": b.get("lots"),
            }
            for b in (raw_filter.get("brands") or [])[:20]
        ],
    }

    return {
        "query": query,
        "total_matches": search_res.get("elementCount", len(items)),
        "offset": search_res.get("offset", offset),
        "limit": search_res.get("limit", limit),
        "search_web_url": build_search_web_url(
            query=query,
            auction_ids=auction_ids,
            category_ids=category_ids,
            brand_ids=brand_ids,
            provinces=provinces,
        ),
        "facets": facets,
        "lots": items,
    }


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def list_highlight_lots(
    mode: Annotated[str, Field(description="'ending_soon' for lots closing soon, or 'featured' for spotlight lots.")] = "ending_soon",
    offset: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=48)] = 16,
    language: Annotated[LanguageCode, Field(description="de_DE or en_US.")] = "de_DE",
    include_extra_details: Annotated[bool, Field(description="Include full descriptions and all image URLs.")] = False,
) -> dict[str, Any]:
    """Browse Aurena's curated 'ending_soon' or 'featured' lots."""
    client = get_client()
    fetch = (
        client.get_ending_soon_lots(offset=offset, limit=limit, language=language)
        if mode == "ending_soon"
        else client.get_featured_lots(offset=offset, limit=limit, language=language)
    )
    res, (categories_map, brands_map, auction_titles) = await asyncio.gather(
        fetch, _get_lookup_maps(client, language)
    )
    lots = [
        format_lot_summary(
            item,
            language=language,
            categories_map=categories_map,
            brands_map=brands_map,
            auction_title=auction_titles.get(int(item.get("aid") or 0)),
            include_extra_details=include_extra_details,
        )
        for item in res.get("items", [])
    ]
    return {"mode": mode, "count": len(lots), "lots": lots}


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def get_lot_details(
    lot_ids: Annotated[list[int], Field(min_length=1, max_length=20, description="One or more numeric lot IDs (Posten-ID).")],
    language: Annotated[LanguageCode, Field(description="de_DE or en_US.")] = "de_DE",
    include_cost_estimate: Annotated[bool, Field(description="Compute buyer's premium + VAT gross cost estimate at the current price.")] = True,
    include_primary_image: Annotated[bool, Field(description="Also embed the primary photo of the first lot directly as an Image content block.")] = False,
) -> ToolResult | dict[str, Any]:
    """Get comprehensive details for one or more lots, including live bids, descriptions, catalog links, and gross cost estimate."""
    client = get_client()
    raw_lots, live_states, (categories_map, brands_map, _), auctions, tax_tables = await asyncio.gather(
        client.get_lots_by_ids(lot_ids),
        client.get_lots_live_state(lot_ids),
        _get_lookup_maps(client, language),
        client.get_active_auctions(),
        client.get_tax_and_fee_tables(),
    )
    auctions_by_id = {int(a["auctionId"]): a for a in auctions if "auctionId" in a}
    tax_map, sales_map, fee_map = tax_tables

    enriched: list[dict[str, Any]] = []
    first_image_url: str | None = None

    for raw in raw_lots:
        lid = int(raw["lid"])
        aid = int(raw.get("aid") or 0)
        parent_auction = auctions_by_id.get(aid)
        auction_summary = (
            format_auction_summary(parent_auction, language=language, include_extra_details=False)
            if parent_auction
            else None
        )

        # Merge live state (endTime, bidCount, highestBid, hasEnded)
        live = live_states.get(lid)
        if live:
            raw = dict(raw)
            if live.get("endTime") is not None:
                raw["et"] = live["endTime"]
            if live.get("bidCount") is not None:
                raw["bc"] = live["bidCount"]
            if live.get("hasEnded") is not None:
                raw["he"] = live["hasEnded"]
            if live.get("transactionStatus") is not None:
                raw["ts"] = live["transactionStatus"]
            if live.get("highestBid") is not None:
                raw["hib"] = live["highestBid"]

        lot_dict = format_lot_summary(
            raw,
            language=language,
            categories_map=categories_map,
            brands_map=brands_map,
            auction_title=auction_summary["title"] if auction_summary else None,
            include_extra_details=True,
            max_image_urls=8,
        )
        if first_image_url is None and lot_dict.get("primary_image_url"):
            first_image_url = lot_dict["primary_image_url"]

        if auction_summary:
            lot_dict["auction"] = {
                "auction_id": auction_summary["auction_id"],
                "title": auction_summary["title"],
                "status": auction_summary["status"],
                "province": auction_summary["province"],
                "province_name": auction_summary["province_name"],
                "city": auction_summary["city"],
                "ending_date_iso": auction_summary["ending_date_iso"],
                "documents": auction_summary["documents"],
                "web_url": auction_summary["web_url"],
            }

        if include_cost_estimate and lot_dict.get("effective_price_eur") is not None:
            cost = calculate_lot_cost(
                float(lot_dict["effective_price_eur"]),
                tax_calc_algorithm=raw.get("tca") or "EU",
                tax_category_id=raw.get("tci"),
                sales_tax_category_id=raw.get("stci"),
                auction_fee_category_id=raw.get("afci"),
                tax_categories=tax_map,
                sales_tax_categories=sales_map,
                auction_fee_categories=fee_map,
                language=language,
            )
            lot_dict["cost_estimate_at_current_price"] = cost.model_dump()

        enriched.append(lot_dict)

    payload = {"count": len(enriched), "lots": enriched}
    if include_primary_image and first_image_url:
        try:
            img_bytes, fmt = await client.fetch_image_bytes(first_image_url, image_size="m")
            return ToolResult(
                content=[
                    TextContent(type="text", text=json.dumps(payload, ensure_ascii=False, indent=2)),
                    Image(data=img_bytes, format=fmt).to_image_content(),
                ],
                structured_content=payload,
            )
        except AurenaAPIError:
            pass
    return payload


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def get_lot_images(
    lot_id: Annotated[int, Field(description="Numeric lot ID (Posten-ID).")],
    indices: Annotated[list[int] | None, Field(description="Specific 0-based image indices to view (e.g. [0, 1, 2]). Defaults to first max_images.")] = None,
    max_images: Annotated[int, Field(ge=1, le=8, description="Maximum number of images to embed directly (1-8).")] = 4,
    resolution: Annotated[Literal["small", "medium", "large"], Field(description="Image resolution: 'medium' (~17KB, best for tokens), 'large' (~65KB, best for reading labels/serials), or 'small' (~2KB).")] = "medium",
    include_urls: Annotated[bool, Field(description="Include full list of all normalized CDN image URLs in text/structured output.")] = True,
) -> ToolResult:
    """Fetch and return a lot's photos directly as native MIME-typed Image content blocks so you can inspect condition visually without separate HTTP fetches."""
    client = get_client()
    lots = await client.get_lots_by_ids([lot_id])
    if not lots:
        raise AurenaAPIError(f"Lot {lot_id} not found")

    raw = lots[0]
    size_code = {"small": "s", "medium": "m", "large": "l"}[resolution]
    raw_urls: list[str] = raw.get("im") or []
    all_large_urls = [normalize_aurena_asset_url(u, image_size="l") or u for u in raw_urls]
    selected_fetch_urls = [normalize_aurena_asset_url(u, image_size=size_code) or u for u in raw_urls]  # type: ignore[arg-type]
    title = pick_localized((raw.get("ld") or {}).get("ti"), "de_DE") or f"Posten {lot_id}"

    if not raw_urls:
        meta = {"lot_id": lot_id, "title": title, "total_images": 0, "image_urls": []}
        return ToolResult(
            content=[TextContent(type="text", text=json.dumps(meta, ensure_ascii=False))],
            structured_content=meta,
        )

    selected_indices = (
        [i for i in indices if 0 <= i < len(raw_urls)][:max_images]
        if indices is not None
        else list(range(min(max_images, len(raw_urls))))
    )

    fetched = await asyncio.gather(
        *[client.fetch_image_bytes(selected_fetch_urls[idx]) for idx in selected_indices],
        return_exceptions=True,
    )

    content_blocks: list[Any] = []
    returned_items: list[dict[str, Any]] = []
    for idx, result in zip(selected_indices, fetched):
        if isinstance(result, Exception):
            returned_items.append({"index": idx, "url": selected_fetch_urls[idx], "error": str(result)})
            continue
        img_bytes, fmt = result
        mime = f"image/{fmt}"
        returned_items.append(
            {"index": idx, "mime_type": mime, "bytes": len(img_bytes), "url": selected_fetch_urls[idx]}
        )
        content_blocks.append(Image(data=img_bytes, format=fmt).to_image_content())

    meta: dict[str, Any] = {
        "lot_id": lot_id,
        "title": title,
        "resolution": resolution,
        "total_images": len(raw_urls),
        "returned_indices": selected_indices,
        "returned_images": returned_items,
    }
    if include_urls:
        meta["all_image_urls"] = all_large_urls

    # Put JSON summary first, followed by native ImageContent blocks
    return ToolResult(
        content=[TextContent(type="text", text=json.dumps(meta, ensure_ascii=False, indent=2)), *content_blocks],
        structured_content=meta,
    )


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def get_lot_bid_history(
    lot_id: Annotated[int, Field(description="Numeric lot ID (Posten-ID).")],
) -> dict[str, Any]:
    """Retrieve chronological bid history and live highest bid status for a lot."""
    client = get_client()
    bids, live_states = await asyncio.gather(
        client.get_lot_bid_history(lot_id),
        client.get_lots_live_state([lot_id]),
    )
    live = live_states.get(lot_id) or {}
    formatted_bids = [
        {
            "amount_eur": b.get("amount"),
            "timestamp_iso": epoch_ms_to_iso(b.get("date")),
        }
        for b in bids
    ]
    total_bids = live.get("bidCount", len(formatted_bids))
    truncated = isinstance(total_bids, int) and total_bids > len(formatted_bids)
    result: dict[str, Any] = {
        "lot_id": lot_id,
        "bid_count": total_bids,
        "bids_returned": len(formatted_bids),
        "truncated": truncated,
        "highest_bid_eur": extract_highest_bid(live.get("highestBid"))
        or (formatted_bids[0]["amount_eur"] if formatted_bids else None),
        "end_time_iso": epoch_ms_to_iso(live.get("endTime")),
        "has_ended": live.get("hasEnded"),
        "bids": formatted_bids,
    }
    if truncated:
        result["note"] = (
            f"aurena.at only exposes the {len(formatted_bids)} most recent bids (newest first) "
            f"out of {total_bids}; earlier bids and bidder identities are not available."
        )
    return result


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def list_auctions(
    status: Annotated[str, Field(description="Filter: 'live' (open+ending), 'open', 'ending', 'upcoming', 'paused', 'all_active', or 'completed'.")] = "live",
    province: Annotated[str | None, Field(description="Filter by province/shipping code (e.g. VIE, NOE, OOE, STMK, SHIP).")] = None,
    search: Annotated[str | None, Field(description="Case-insensitive keyword filter on auction title/description.")] = None,
    offset: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=50)] = 20,
    language: Annotated[LanguageCode, Field(description="de_DE or en_US.")] = "de_DE",
    include_extra_details: Annotated[bool, Field(description="Include inspection/pickup dates, location address, contact, bidding steps, and all image URLs.")] = False,
) -> dict[str, Any]:
    """List active, upcoming, or completed auctions on aurena.at along with Auktionskatalog PDF links."""
    client = get_client()
    if status == "completed":
        comp = await client.get_completed_auctions(offset=offset, limit=limit, language=language)
        raw_items = comp.get("items", [])
        if province:
            raw_items = [a for a in raw_items if (a.get("location") or {}).get("state") == province.upper()]
        if search:
            q = search.lower()
            raw_items = [
                a for a in raw_items
                if q in pick_localized((a.get("langData") or {}).get("titles"), language).lower()
                or q in pick_localized((a.get("langData") or {}).get("shortDescriptions"), language).lower()
            ]
        auctions = [
            format_auction_summary(a, language=language, include_extra_details=include_extra_details)
            for a in raw_items
        ]
        return {
            "status_filter": status,
            "total_matches": comp.get("elementCount", len(auctions)),
            "offset": offset,
            "limit": limit,
            "auctions": auctions,
        }

    raw_auctions, avail_map = await asyncio.gather(
        client.get_active_auctions(),
        client.get_available_lots_map(),
    )
    allowed_ids = AUCTION_STATUS_FILTER_MAP.get(status, AUCTION_STATUS_FILTER_MAP["live"])
    filtered = [a for a in raw_auctions if int(a.get("statusId") or 0) in allowed_ids]
    if province:
        prov_up = province.upper()
        filtered = [a for a in filtered if (a.get("location") or {}).get("state") == prov_up]
    if search:
        q = search.lower()
        filtered = [
            a for a in filtered
            if q in pick_localized((a.get("langData") or {}).get("titles"), language).lower()
            or q in pick_localized((a.get("langData") or {}).get("shortDescriptions"), language).lower()
            or q in pick_localized((a.get("langData") or {}).get("categoryDescriptions"), language).lower()
        ]

    # Sort ending soonest first
    filtered.sort(key=lambda a: (a.get("timeInfo") or {}).get("endingDate") or float("inf"))
    page = filtered[offset : offset + limit]
    auctions = [
        format_auction_summary(
            a,
            language=language,
            available_lots_map=avail_map,
            include_extra_details=include_extra_details,
        )
        for a in page
    ]
    return {
        "status_filter": status,
        "total_matches": len(filtered),
        "offset": offset,
        "limit": limit,
        "auctions": auctions,
    }


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def get_auction_details(
    auction_id: Annotated[int, Field(description="Numeric auction ID (Auktions-ID).")],
    language: Annotated[LanguageCode, Field(description="de_DE or en_US.")] = "de_DE",
    include_lots_preview: Annotated[bool, Field(description="Also fetch the first 12 lots in this auction.")] = True,
) -> dict[str, Any]:
    """Get full metadata for a specific auction, including Auktionskatalog PDF URLs, pickup/inspection schedule, location, contact, and bidding steps."""
    client = get_client()
    raw_auctions, avail_map, live_status = await asyncio.gather(
        client.get_active_auctions(),
        client.get_available_lots_map(),
        client.get_auction_status(auction_id),
    )
    raw = next((a for a in raw_auctions if int(a.get("auctionId", -1)) == auction_id), None)
    if raw is None:
        raise AurenaAPIError(f"Auction {auction_id} not found in active auctions")

    raw = dict(raw)
    if live_status.get("statusId") is not None:
        raw["statusId"] = live_status["statusId"]

    detail = format_auction_summary(
        raw,
        language=language,
        available_lots_map=avail_map,
        include_extra_details=True,
    )

    if include_lots_preview:
        lot_res, (categories_map, brands_map, _) = await asyncio.gather(
            client.search_lots(auction_ids=[auction_id], limit=12, sort="LOT_SEQUENCE", sort_order="ASC", language=language),
            _get_lookup_maps(client, language),
        )
        detail["lots_preview"] = [
            _compact_lot(
                format_lot_summary(
                    item,
                    language=language,
                    categories_map=categories_map,
                    brands_map=brands_map,
                    auction_title=detail["title"],
                    include_extra_details=False,
                )
            )
            for item in lot_res.get("items", [])
        ]
    return detail


def _compact_lot(lot: dict[str, Any]) -> dict[str, Any]:
    """Lot summary without image URLs and repeated auction fields, for previews inside an auction."""
    for key in ("primary_image_url", "primary_thumbnail_url", "auction_title", "auction_id"):
        lot.pop(key, None)
    return lot


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def get_auction_images(
    auction_id: Annotated[int, Field(description="Numeric auction ID.")],
    max_images: Annotated[int, Field(ge=1, le=6)] = 3,
) -> ToolResult:
    """Fetch and return an auction's banner/overview photos directly as MIME-typed Image blocks plus URLs."""
    client = get_client()
    raw_auctions = await client.get_active_auctions()
    raw = next((a for a in raw_auctions if int(a.get("auctionId", -1)) == auction_id), None)
    if raw is None:
        raise AurenaAPIError(f"Auction {auction_id} not found")

    urls: list[str] = [normalize_aurena_asset_url(u) or u for u in (raw.get("images") or [])]
    title = pick_localized((raw.get("langData") or {}).get("titles"), "de_DE") or f"Auktion {auction_id}"
    selected = urls[:max_images]
    fetched = await asyncio.gather(
        *[client.fetch_image_bytes(u) for u in selected],
        return_exceptions=True,
    )

    blocks: list[Any] = []
    returned: list[dict[str, Any]] = []
    for idx, res in enumerate(fetched):
        if isinstance(res, Exception):
            returned.append({"index": idx, "url": selected[idx], "error": str(res)})
        else:
            img_bytes, fmt = res
            returned.append({"index": idx, "mime_type": f"image/{fmt}", "bytes": len(img_bytes), "url": selected[idx]})
            blocks.append(Image(data=img_bytes, format=fmt).to_image_content())

    meta = {"auction_id": auction_id, "title": title, "total_images": len(urls), "all_image_urls": urls, "returned": returned}
    return ToolResult(
        content=[TextContent(type="text", text=json.dumps(meta, ensure_ascii=False, indent=2)), *blocks],
        structured_content=meta,
    )


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def list_categories_and_brands(
    language: Annotated[LanguageCode, Field(description="de_DE or en_US.")] = "de_DE",
) -> dict[str, Any]:
    """Return active Aurena category IDs, brand IDs, and Austrian province/shipping codes with lot counts."""
    client = get_client()
    data = await client.get_categories_and_brands(language)
    categories = [
        {
            "id": c["id"],
            "name": localize_category_name(c["id"], pick_localized(c.get("names"), language), language),
            "lots": c.get("lots", 0),
        }
        for c in data.get("categories", [])
    ]
    brands = [
        {"id": b["id"], "name": pick_localized(b.get("names"), language), "lots": b.get("lots", 0)}
        for b in data.get("brands", [])
    ]
    return {
        "language": language,
        "categories": categories,
        "brands": brands,
        "provinces": [{"code": k, "name": v} for k, v in PROVINCE_NAMES.items()],
    }


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def calculate_total_cost(
    bid_amount_eur: Annotated[float, Field(gt=0, description="Target net hammer bid amount in EUR.")],
    lot_id: Annotated[int | None, Field(description="Optional lot ID to automatically load that lot's exact tax and fee rules.")] = None,
    language: Annotated[LanguageCode, Field(description="de_DE or en_US.")] = "de_DE",
) -> dict[str, Any]:
    """Calculate total gross cost (hammer price + buyer's premium + VAT) for a bid on aurena.at."""
    client = get_client()
    tax_map, sales_map, fee_map = await client.get_tax_and_fee_tables()
    tca = "EU"
    tci = None
    stci = 1
    afci = 1
    lot_title = None
    if lot_id is not None:
        lots = await client.get_lots_by_ids([lot_id])
        if not lots:
            raise AurenaAPIError(f"Lot {lot_id} not found")
        lot = lots[0]
        tca = lot.get("tca") or "EU"
        tci = lot.get("tci")
        stci = lot.get("stci")
        afci = lot.get("afci")
        lot_title = pick_localized((lot.get("ld") or {}).get("ti"), language)

    breakdown = calculate_lot_cost(
        bid_amount_eur,
        tax_calc_algorithm=tca,
        tax_category_id=tci,
        sales_tax_category_id=stci,
        auction_fee_category_id=afci,
        tax_categories=tax_map,
        sales_tax_categories=sales_map,
        auction_fee_categories=fee_map,
        language=language,
    )
    result = breakdown.model_dump()
    if lot_id is not None:
        result["lot_id"] = lot_id
        result["lot_title"] = lot_title
    return result


# --- MCP Resources ---

@mcp.resource("aurena://lot/{lot_id}", mime_type="application/json")
async def resource_lot(lot_id: int) -> str:
    """Live JSON representation of an Aurena lot including auction & cost estimate."""
    res = await get_lot_details(lot_ids=[lot_id], include_cost_estimate=True, include_primary_image=False)
    data = res.structured_content if isinstance(res, ToolResult) else res
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.resource("aurena://lot/{lot_id}/image/{index}", mime_type="image/jpeg")
async def resource_lot_image(lot_id: int, index: int) -> bytes:
    """Direct binary image resource for a lot photo (0-based index)."""
    client = get_client()
    lots = await client.get_lots_by_ids([lot_id])
    if not lots:
        raise AurenaAPIError(f"Lot {lot_id} not found")
    urls: list[str] = lots[0].get("im") or []
    if index < 0 or index >= len(urls):
        raise AurenaAPIError(f"Image index {index} out of range (0..{len(urls) - 1})")
    img_bytes, _fmt = await client.fetch_image_bytes(urls[index], image_size="m")
    return img_bytes


@mcp.resource("aurena://auction/{auction_id}", mime_type="application/json")
async def resource_auction(auction_id: int) -> str:
    """Live JSON representation of an Aurena auction including catalog PDF links."""
    data = await get_auction_details(auction_id=auction_id, include_lots_preview=True)
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.resource("aurena://tax-and-fees", mime_type="application/json")
async def resource_tax_and_fees() -> str:
    """Aurena tax categories and buyer's premium schedule."""
    client = get_client()
    tax_map, sales_map, fee_map = await client.get_tax_and_fee_tables()
    return json.dumps(
        {
            "legacy_tax_categories": list(tax_map.values()),
            "sales_tax_categories": list(sales_map.values()),
            "auction_fee_categories": list(fee_map.values()),
        },
        ensure_ascii=False,
        indent=2,
    )


# --- MCP Prompts ---

@mcp.prompt()
def find_auction_bargains(
    keywords: str,
    province: str = "",
    max_gross_budget_eur: float = 500.0,
) -> str:
    """Search aurena.at for undervalued lots within a gross EUR budget."""
    prov_clause = f" in province {province}" if province else ""
    return (
        f"Search aurena.at for '{keywords}'{prov_clause} using search_lots. "
        f"For the top 5 most promising lots, call get_lot_details to check live bids and "
        f"gross landed cost (must be <= {max_gross_budget_eur:.2f} EUR including buyer's premium and VAT), "
        f"inspect primary photos with get_lot_images, and summarize each lot with its canonical aurena.at URL."
    )


@mcp.prompt()
def inspect_lot_condition(lot_id: int) -> str:
    """Visually inspect an Aurena lot's photos, specs, and pickup terms."""
    return (
        f"Inspect lot {lot_id} on aurena.at: call get_lot_details(lot_ids=[{lot_id}]) and "
        f"get_lot_images(lot_id={lot_id}, max_images=6) to examine the photos directly. "
        f"Report visible condition, wear, included accessories, shipping vs. pickup terms, "
        f"current bid + total gross estimate, and provide the web_url and catalog PDF link if available."
    )


def create_asgi_app(path: str = "/mcp"):
    return mcp.http_app(path=path, transport="streamable-http", stateless_http=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Aurena.at Read-Only MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default=os.environ.get("MCP_TRANSPORT", "stdio"),
        help="MCP transport mode (default: stdio)",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("MCP_HOST", "127.0.0.1"),
        help="HTTP bind host for streamable-http",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("MCP_PORT", "8765")),
        help="HTTP port for streamable-http",
    )
    parser.add_argument(
        "--path",
        default="/mcp",
        help="HTTP mount path for streamable-http",
    )
    args = parser.parse_args()

    if args.transport == "streamable-http":
        import uvicorn

        app = create_asgi_app(path=args.path)
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    else:
        mcp.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
