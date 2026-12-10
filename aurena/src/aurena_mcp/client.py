"""Async HTTP client for aurena.at read-only package APIs and S3 image assets."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from .models import (
    AURENA_API_BASE,
    DEFAULT_AUCTION_ROOM,
    PKG_ACTIVE_AUCTIONS,
    PKG_AUCTION_AVAILABLE_LOTS,
    PKG_AUCTION_FEE_CATEGORIES,
    PKG_AUCTION_STATUS,
    PKG_CATEGORIES_AND_BRANDS,
    PKG_COMPLETED_AUCTIONS,
    PKG_ENDING_SOON_LOTS,
    PKG_FEATURED_LOTS,
    PKG_LOT_BID_HISTORY,
    PKG_LOTS_BY_IDS,
    PKG_LOTS_LIVE_STATE,
    PKG_SALES_TAX_CATEGORIES,
    PKG_SEARCH_LOTS,
    PKG_TAX_CATEGORIES,
    normalize_aurena_asset_url,
)

ALLOWED_IMAGE_HOSTS = {
    "documents.bucket.prod.aurena.services",
    "aurena.s3.amazonaws.com",
    "aurena.s3.eu-central-1.amazonaws.com",
    "aurenastatic.s3.eu-central-1.amazonaws.com",
    "www.aurena.at",
    "aurena.at",
}

MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 8 MiB safety cap per image

SEARCH_PAGE_SIZE = 96  # the most lots upstream returns per search request


class AurenaAPIError(RuntimeError):
    """Raised when an upstream aurena.at request fails."""


class _TTLCacheEntry:
    __slots__ = ("value", "expires_at")

    def __init__(self, value: Any, ttl_seconds: float) -> None:
        self.value = value
        self.expires_at = time.monotonic() + ttl_seconds


class AurenaClient:
    """Async client wrapping aurena.at read-only endpoints with TTL caching."""

    def __init__(
        self,
        *,
        auction_room: str = DEFAULT_AUCTION_ROOM,
        timeout: float = 20.0,
    ) -> None:
        self.auction_room = auction_room
        self._headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": f"https://{auction_room}",
            "Referer": f"https://{auction_room}/",
            "aurena-auction-room": auction_room,
            "User-Agent": "aurena-mcp/0.1.0 (+https://modelcontextprotocol.io)",
        }
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=True,
            headers={"User-Agent": self._headers["User-Agent"]},
        )
        self._cache: dict[str, _TTLCacheEntry] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    def _get_cached(self, key: str) -> Any | None:
        entry = self._cache.get(key)
        if entry is None:
            return None
        if time.monotonic() >= entry.expires_at:
            self._cache.pop(key, None)
            return None
        return entry.value

    def _set_cached(self, key: str, value: Any, ttl_seconds: float) -> Any:
        self._cache[key] = _TTLCacheEntry(value, ttl_seconds)
        return value

    async def call_package(self, package_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{AURENA_API_BASE}/{package_id}"
        try:
            resp = await self._http.post(url, json=payload or {}, headers=self._headers)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError as exc:
            raise AurenaAPIError(f"Aurena API HTTP error on package {package_id}: {exc}") from exc
        except ValueError as exc:
            raise AurenaAPIError(f"Invalid JSON returned by package {package_id}: {exc}") from exc

        if isinstance(data, dict) and "errCode" in data:
            raise AurenaAPIError(f"Aurena API error code {data['errCode']} on package {package_id}")
        return data

    async def get_active_auctions(self, *, use_cache: bool = True) -> list[dict[str, Any]]:
        if use_cache:
            cached = self._get_cached("active_auctions")
            if cached is not None:
                return cached
        data = await self.call_package(PKG_ACTIVE_AUCTIONS, {})
        items = data.get("items", [])
        return self._set_cached("active_auctions", items, ttl_seconds=60.0)

    async def get_available_lots_map(self) -> dict[int, int]:
        cached = self._get_cached("available_lots")
        if cached is not None:
            return cached
        data = await self.call_package(PKG_AUCTION_AVAILABLE_LOTS, {"languageCode": "de_DE"})
        mapping = {int(item["id"]): int(item.get("availableLots", 0)) for item in data.get("items", [])}
        return self._set_cached("available_lots", mapping, ttl_seconds=60.0)

    async def get_completed_auctions(
        self,
        *,
        offset: int = 0,
        limit: int = 24,
        language: str = "de_DE",
    ) -> dict[str, Any]:
        return await self.call_package(
            PKG_COMPLETED_AUCTIONS,
            {"offset": offset, "limit": limit, "languageCode": language},
        )

    async def get_auction_status(self, auction_id: int) -> dict[str, Any]:
        return await self.call_package(PKG_AUCTION_STATUS, {"id": auction_id})

    async def get_categories_and_brands(self, language: str = "de_DE") -> dict[str, Any]:
        cache_key = f"cat_brand:{language}"
        cached = self._get_cached(cache_key)
        if cached is not None:
            return cached
        data = await self.call_package(PKG_CATEGORIES_AND_BRANDS, {"languageCode": language})
        return self._set_cached(cache_key, data, ttl_seconds=300.0)

    async def get_tax_and_fee_tables(self) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
        cached = self._get_cached("tax_fee_tables")
        if cached is not None:
            return cached
        tax_data = await self.call_package(PKG_TAX_CATEGORIES, {})
        sales_data = await self.call_package(PKG_SALES_TAX_CATEGORIES, {})
        fee_data = await self.call_package(PKG_AUCTION_FEE_CATEGORIES, {})
        tax_map = {int(x["id"]): x for x in tax_data.get("items", [])}
        sales_map = {int(x["id"]): x for x in sales_data.get("items", [])}
        fee_map = {int(x["id"]): x for x in fee_data.get("items", [])}
        return self._set_cached("tax_fee_tables", (tax_map, sales_map, fee_map), ttl_seconds=600.0)

    async def search_lots(
        self,
        *,
        query: str | None = None,
        auction_ids: list[int] | None = None,
        category_ids: list[int] | None = None,
        brand_ids: list[int] | None = None,
        provinces: list[str] | None = None,
        sort: str | None = None,
        sort_order: str | None = None,
        offset: int = 0,
        limit: int = 24,
        language: str = "de_DE",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "offset": max(0, offset),
            "limit": max(1, min(96, limit)),
            "languageCode": language,
            "filter": {
                "auctions": auction_ids or [],
                "bidCount": None,
                "brands": brand_ids or [],
                "categories": [[cid] for cid in (category_ids or [])],
                "provinces": provinces or [],
            },
        }
        if query and query.strip():
            payload["query"] = query.strip()
        if sort:
            payload["sort"] = sort
            payload["sortOrder"] = sort_order or "ASC"
        return await self.call_package(PKG_SEARCH_LOTS, payload)

    async def auction_ids_excluding(
        self,
        exclude: list[int],
        *,
        auction_ids: list[int] | None = None,
        query: str | None = None,
        category_ids: list[int] | None = None,
        brand_ids: list[int] | None = None,
        provinces: list[str] | None = None,
        language: str = "de_DE",
    ) -> list[int]:
        """Auction IDs to search in when some auctions must be left out.

        Upstream can only filter by an include list, so the exclusion is turned into one: the auctions that
        have matches for this query and filters (a one-lot probe returns them as a facet) minus the excluded
        ones. Counts and pagination then stay exact. An empty result means nothing is left to search.
        """
        excluded = {int(a) for a in exclude}
        if auction_ids:
            return [int(a) for a in auction_ids if int(a) not in excluded]
        probe = await self.search_lots(
            query=query,
            category_ids=category_ids,
            brand_ids=brand_ids,
            provinces=provinces,
            limit=1,
            language=language,
        )
        present = (probe.get("filter") or {}).get("auctions") or []
        return [int(a) for a in present if int(a) not in excluded]

    async def search_all_lots(
        self, *, pool: int, concurrency: int = 5, **search_kwargs: Any
    ) -> list[dict[str, Any]]:
        """Every lot of a result set whose size (``pool``) is known, fetched page by page in upstream order."""
        semaphore = asyncio.Semaphore(concurrency)

        async def one_page(offset: int) -> list[dict[str, Any]]:
            async with semaphore:
                res = await self.search_lots(offset=offset, limit=SEARCH_PAGE_SIZE, **search_kwargs)
            return res.get("items") or []

        pages = await asyncio.gather(*(one_page(off) for off in range(0, max(0, pool), SEARCH_PAGE_SIZE)))
        return [item for page in pages for item in page]

    async def get_ending_soon_lots(self, *, offset: int = 0, limit: int = 24, language: str = "de_DE") -> dict[str, Any]:
        return await self.call_package(
            PKG_ENDING_SOON_LOTS,
            {"offset": max(0, offset), "limit": max(1, min(48, limit)), "languageCode": language, "filter": {}},
        )

    async def get_featured_lots(self, *, offset: int = 0, limit: int = 24, language: str = "de_DE") -> dict[str, Any]:
        return await self.call_package(
            PKG_FEATURED_LOTS,
            {"offset": max(0, offset), "limit": max(1, min(48, limit)), "languageCode": language, "filter": {}},
        )

    async def get_lots_by_ids(self, lot_ids: list[int]) -> list[dict[str, Any]]:
        if not lot_ids:
            return []
        data = await self.call_package(PKG_LOTS_BY_IDS, {"ids": lot_ids})
        return data.get("items", [])

    async def get_lots_live_state(self, lot_ids: list[int]) -> dict[int, dict[str, Any]]:
        if not lot_ids:
            return {}
        data = await self.call_package(PKG_LOTS_LIVE_STATE, {"ids": lot_ids})
        return {int(item["lotId"]): item for item in data.get("items", []) if "lotId" in item}

    async def get_lot_bid_history(self, lot_id: int) -> list[dict[str, Any]]:
        data = await self.call_package(PKG_LOT_BID_HISTORY, {"id": lot_id})
        return data.get("bids", [])

    async def fetch_image_bytes(
        self, url: str, *, image_size: str | None = None
    ) -> tuple[bytes, str]:
        """Download an image from a verified Aurena CDN/S3 URL and return (bytes, format)."""
        target_url = normalize_aurena_asset_url(url, image_size=image_size) or url  # type: ignore[arg-type]
        parsed = urlparse(target_url)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_IMAGE_HOSTS:
            raise AurenaAPIError(f"Blocked non-Aurena image host: {parsed.hostname}")

        try:
            resp = await self._http.get(target_url)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise AurenaAPIError(f"Failed to fetch image {target_url}: {exc}") from exc

        if len(resp.content) > MAX_IMAGE_BYTES:
            raise AurenaAPIError(f"Image exceeds {MAX_IMAGE_BYTES} byte safety cap")

        content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        fmt = "jpeg"
        if content_type in ("image/png", "png"):
            fmt = "png"
        elif content_type in ("image/webp", "webp"):
            fmt = "webp"
        elif content_type in ("image/gif", "gif"):
            fmt = "gif"
        elif target_url.lower().endswith(".png"):
            fmt = "png"
        elif target_url.lower().endswith(".webp"):
            fmt = "webp"
        return resp.content, fmt
