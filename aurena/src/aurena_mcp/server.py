"""Aurena.at Read-Only MCP Server built with FastMCP 4.2.8+ and MCP 2.3+."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections import Counter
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
from .search import (
    CategoryNameError,
    ParsedQuery,
    category_labels,
    lot_matches,
    lot_tokens,
    name_matches,
    parse_query,
    resolve_category_names,
    result_hint,
)

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

SKILLS_ROOT = Path(__file__).resolve().parent.parent.parent / "skills"

# Partial ("NUC*") and excluded ("-Wyse") words are checked locally against the lots that the whole-word part of
# the query returns. 2400 lots = 25 upstream pages (about 7 MB, a few seconds); above that the search says so
# instead of guessing.
MAX_SCAN_LOTS = 2400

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


def _slim_lot(lot: dict[str, Any], *, images: bool = False) -> dict[str, Any]:
    """Lot summary for list views: no thumbnail, the primary image URL only on request, no null values."""
    lot.pop("primary_thumbnail_url", None)
    primary = lot.pop("primary_image_url", None)
    if images and primary:
        lot["primary_image_url"] = primary
    slim = {key: value for key, value in lot.items() if value is not None}
    if isinstance(slim.get("extra"), dict):
        slim["extra"] = {key: value for key, value in slim["extra"].items() if value is not None}
    return slim


def _facets_from_filter(
    raw_filter: dict[str, Any], auction_titles: dict[int, str], language: str
) -> dict[str, Any]:
    return {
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


def _facets_from_lots(
    lots: list[dict[str, Any]], auction_titles: dict[int, str], brands_map: dict[int, str]
) -> dict[str, Any]:
    """Facets for a locally filtered result, counted from the matching lots themselves."""
    per_auction = Counter(int(lot.get("aid") or 0) for lot in lots)
    per_brand = Counter(lot["brd"] for lot in lots if lot.get("brd"))
    return {
        "matching_auctions": [
            {"auction_id": aid, "title": auction_titles.get(aid), "lots": n}
            for aid, n in per_auction.most_common(20)
        ],
        "brands": [
            {"id": brand_id, "name": brands_map.get(brand_id), "lots": n}
            for brand_id, n in per_brand.most_common(20)
        ],
    }


async def _run_search(
    client: AurenaClient,
    parsed: ParsedQuery,
    *,
    offset: int,
    limit: int,
    filters: dict[str, Any],
) -> dict[str, Any]:
    """Search upstream for the whole words of a query; apply partial/excluded words locally when affordable.

    Without partial or excluded words this is one upstream request. With them, the lots matching the whole-word
    part and the filters are fetched (at most MAX_SCAN_LOTS) and filtered here, which keeps totals and paging
    exact. When that pool is too large nothing is guessed: the search falls back to whole words only and the
    result says so in ``notice``.
    """
    if not parsed.needs_local:
        res = await client.search_lots(query=parsed.upstream_query, offset=offset, limit=limit, **filters)
        return {
            "items": res.get("items") or [],
            "total": res.get("elementCount"),
            "offset": res.get("offset", offset),
            "limit": res.get("limit", limit),
            "filter": res.get("filter") or {},
            "query_used": parsed.upstream_query,
        }

    probe = await client.search_lots(query=parsed.upstream_query, offset=0, limit=1, **filters)
    pool = int(probe.get("elementCount") or 0)
    if pool <= MAX_SCAN_LOTS:
        candidates = (
            await client.search_all_lots(pool=pool, query=parsed.upstream_query, **filters) if pool else []
        )
        matched = [lot for lot in candidates if lot_matches(parsed, lot_tokens(lot))]
        local_filter: dict[str, Any] = {}
        if parsed.partial:
            local_filter["partial"] = parsed.partial_labels
        if parsed.exclude:
            local_filter["exclude"] = parsed.exclude_labels
        local_filter["scanned"] = len(candidates)
        return {
            "items": matched[offset : offset + limit],
            "total": len(matched),
            "offset": offset,
            "limit": limit,
            "matched": matched,
            "query_used": parsed.upstream_query,
            "local_filter": local_filter,
        }

    res = await client.search_lots(query=parsed.fallback_query, offset=offset, limit=limit, **filters)
    ignored: list[str] = []
    if parsed.partial:
        ignored.append("partial words searched as whole words: " + ", ".join(parsed.partial_labels))
    if parsed.exclude:
        ignored.append("exclusions not applied: " + ", ".join(parsed.exclude_labels))
    return {
        "items": res.get("items") or [],
        "total": res.get("elementCount"),
        "offset": res.get("offset", offset),
        "limit": res.get("limit", limit),
        "filter": res.get("filter") or {},
        "query_used": parsed.fallback_query,
        "notice": (
            f"Local matching skipped: the whole-word part of the query matches {pool:,} lots and at most "
            f"{MAX_SCAN_LOTS:,} can be scanned ({'; '.join(ignored)}). Narrow the search with category_names, "
            "category_ids, auction_ids or provinces, or add a whole word."
        ),
    }


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def search_lots(
    query: Annotated[str | None, Field(description=(
        "Keywords, German or English (e.g. 'Drehbank', 'Mini PC'). Words match whole words and all must be present; "
        "'-' and '/' split words ('Mini-PC' = 'Mini PC'). Put * at the start or end of a word for partial matches "
        "('NUC*' also finds NUC7i3BNH, '*BNH', '*7i3*') and - in front to exclude a word ('-Wyse'). Partial and "
        "excluded words are checked locally, so pair them with a whole word or a category/auction/province filter."
    ))] = None,
    auction_ids: Annotated[list[int] | None, Field(description="Only these auction IDs.")] = None,
    exclude_auction_ids: Annotated[list[int] | None, Field(description="Leave out these auction IDs (see facets.matching_auctions or a lot's auction_id).")] = None,
    category_ids: Annotated[list[int] | None, Field(description="Filter by category IDs.")] = None,
    category_names: Annotated[list[str] | None, Field(description="Filter by category names instead of IDs: German or English, partial ok (e.g. ['computers', 'Werkzeug']).")] = None,
    brand_ids: Annotated[list[int] | None, Field(description="Filter by brand IDs (look up with list_categories_and_brands(query=...)).")] = None,
    provinces: Annotated[list[str] | None, Field(description="Austrian province or shipping codes: VIE, NOE, OOE, STMK, KTN, SBG, TIR, VBG, BGL, SHIP, GER, SWZ.")] = None,
    sort: Annotated[SortField | None, Field(description="Sort field: END_TIME, PRICE, BID_COUNT, or LOT_SEQUENCE.")] = None,
    sort_order: Annotated[SortOrder, Field(description="Sort direction: ASC or DESC.")] = "ASC",
    offset: Annotated[int, Field(ge=0, description="Pagination offset.")] = 0,
    limit: Annotated[int, Field(ge=1, le=96, description="Maximum lots to return (1-96).")] = 20,
    language: Annotated[LanguageCode, Field(description="Response language: de_DE or en_US.")] = "de_DE",
    include_extra_details: Annotated[bool, Field(description="Include full descriptions, all image URLs, documents, and tax/fee category IDs.")] = False,
    include_images: Annotated[bool, Field(description="Add a primary_image_url to each lot. Off by default to save context; get_lot_images shows the photos.")] = False,
) -> dict[str, Any]:
    """Search active auction lots on aurena.at. Returns compact lot summaries plus facets (auctions, brands, provinces) for narrowing the search."""
    client = get_client()
    parsed = parse_query(query)

    resolved_categories: dict[str, list[dict[str, Any]]] | None = None
    if category_names:
        categories_data = await client.get_categories_and_brands(language)
        try:
            name_ids, resolved_categories = resolve_category_names(
                category_names, categories_data.get("categories", []), language
            )
        except CategoryNameError as exc:
            raise AurenaAPIError(str(exc)) from exc
        category_ids = list(dict.fromkeys([*(category_ids or []), *name_ids]))

    search_auction_ids = auction_ids
    if exclude_auction_ids:
        search_auction_ids = await client.auction_ids_excluding(
            exclude_auction_ids,
            auction_ids=auction_ids,
            query=parsed.upstream_query,
            category_ids=category_ids,
            brand_ids=brand_ids,
            provinces=provinces,
            language=language,
        )
        if not search_auction_ids:
            return {
                "query": query,
                "total_matches": 0,
                "offset": offset,
                "limit": limit,
                "notice": "Every matching lot is in an excluded auction.",
                "lots": [],
            }

    filters: dict[str, Any] = {
        "auction_ids": search_auction_ids,
        "category_ids": category_ids,
        "brand_ids": brand_ids,
        "provinces": provinces,
        "sort": sort,
        "sort_order": sort_order,
        "language": language,
    }
    outcome, (categories_map, brands_map, auction_titles) = await asyncio.gather(
        _run_search(client, parsed, offset=offset, limit=limit, filters=filters),
        _get_lookup_maps(client, language),
    )

    lots = [
        _slim_lot(
            format_lot_summary(
                item,
                language=language,
                categories_map=categories_map,
                brands_map=brands_map,
                auction_title=auction_titles.get(int(item.get("aid") or 0)),
                include_extra_details=include_extra_details,
            ),
            images=include_images,
        )
        for item in outcome["items"]
    ]
    facets = (
        _facets_from_lots(outcome["matched"], auction_titles, brands_map)
        if "matched" in outcome
        else _facets_from_filter(outcome.get("filter") or {}, auction_titles, language)
    )
    total = outcome["total"] if outcome["total"] is not None else len(lots)

    result: dict[str, Any] = {"query": query}
    typed_query = " ".join((query or "").split()) or None
    if outcome["query_used"] != typed_query:
        result["query_used"] = outcome["query_used"]  # e.g. 'Mini-PC' was searched as 'Mini PC'
    result["total_matches"] = total
    result["offset"] = outcome["offset"]
    result["limit"] = outcome["limit"]
    if not exclude_auction_ids:  # an exclusion cannot be expressed as an aurena.at search link
        result["search_web_url"] = build_search_web_url(
            query=outcome["query_used"],
            auction_ids=auction_ids,
            category_ids=category_ids,
            brand_ids=brand_ids,
            provinces=provinces,
        )
    if resolved_categories:
        result["categories_resolved"] = resolved_categories
    if "local_filter" in outcome:
        result["local_filter"] = outcome["local_filter"]
    if outcome.get("notice"):
        result["notice"] = outcome["notice"]
    hint = result_hint(parsed, total)
    if hint:
        result["hint"] = hint
    result["facets"] = facets
    result["lots"] = lots
    return result


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
async def list_highlight_lots(
    mode: Annotated[str, Field(description="'ending_soon' for lots closing soon, or 'featured' for spotlight lots.")] = "ending_soon",
    offset: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=48)] = 16,
    language: Annotated[LanguageCode, Field(description="de_DE or en_US.")] = "de_DE",
    include_extra_details: Annotated[bool, Field(description="Include full descriptions and all image URLs.")] = False,
    include_images: Annotated[bool, Field(description="Add a primary_image_url to each lot (off by default to save context).")] = False,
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
        _slim_lot(
            format_lot_summary(
                item,
                language=language,
                categories_map=categories_map,
                brands_map=brands_map,
                auction_title=auction_titles.get(int(item.get("aid") or 0)),
                include_extra_details=include_extra_details,
            ),
            images=include_images,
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
        if first_image_url is None:
            first_image_url = lot_dict.get("primary_image_url")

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

        enriched.append(_slim_lot(lot_dict))  # extra.image_urls already lists the photos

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
    lots_preview: Annotated[int, Field(ge=0, le=24, description="Also return the first N lots of this auction (0 = none). To find specific lots use search_lots(auction_ids=[id], query=...).")] = 0,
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

    if lots_preview:
        lot_res, (categories_map, brands_map, _) = await asyncio.gather(
            client.search_lots(auction_ids=[auction_id], limit=lots_preview, sort="LOT_SEQUENCE", sort_order="ASC", language=language),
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
    """Lot summary without image URLs, null values and repeated auction fields, for previews inside an auction."""
    for key in ("auction_title", "auction_id"):
        lot.pop(key, None)
    return _slim_lot(lot)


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
    query: Annotated[str | None, Field(description="Only list categories, brands and provinces whose name contains this text (German or English, e.g. 'comput', 'werkzeug'). Omit to list everything.")] = None,
    language: Annotated[LanguageCode, Field(description="de_DE or en_US.")] = "de_DE",
) -> dict[str, Any]:
    """Look up active Aurena category IDs, brand IDs and Austrian province/shipping codes with lot counts. Pass query to look things up by name instead of listing everything."""
    client = get_client()
    data = await client.get_categories_and_brands(language)

    categories: list[dict[str, Any]] = []
    for c in data.get("categories", []):
        name = localize_category_name(c["id"], pick_localized(c.get("names"), language), language)
        if query and not name_matches(query, [name, *category_labels(c)]):
            continue
        categories.append({"id": c["id"], "name": name, "lots": c.get("lots", 0)})

    brands: list[dict[str, Any]] = []
    for b in data.get("brands", []):
        name = pick_localized(b.get("names"), language)
        if query and not name_matches(query, [name]):
            continue
        brands.append({"id": b["id"], "name": name, "lots": b.get("lots", 0)})

    provinces = [
        {"code": code, "name": name}
        for code, name in PROVINCE_NAMES.items()
        if not query or name_matches(query, [code, name])
    ]
    result: dict[str, Any] = {"language": language}
    if query:
        result["query"] = query
    result.update(categories=categories, brands=brands, provinces=provinces)
    return result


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
    data = await get_auction_details(auction_id=auction_id)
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
