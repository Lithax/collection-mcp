"""Tests for the usability fixes: bid history truncation, category names/ids, leaner lot output."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from aurena_mcp import server
from aurena_mcp.models import CATEGORY_NAMES_EN, format_lot_summary, localize_category_name


def _tool_fn(tool: Any):
    """FastMCP wraps decorated tools; fall back to the plain function if it is not wrapped."""
    return getattr(tool, "fn", tool)


# ---------------------------------------------------------------- bid history (a)


class _FakeClient:
    def __init__(self, bids: list[dict[str, Any]], live: dict[str, Any]) -> None:
        self._bids = bids
        self._live = live

    async def get_lot_bid_history(self, lot_id: int) -> list[dict[str, Any]]:
        return self._bids

    async def get_lots_live_state(self, lot_ids: list[int]) -> dict[int, dict[str, Any]]:
        return {lot_ids[0]: self._live}


def _bids(n: int) -> list[dict[str, Any]]:
    return [{"amount": 100 + i, "date": 1_796_838_429_000 - i * 1000} for i in range(n)][::-1]


def test_bid_history_reports_truncation(monkeypatch: pytest.MonkeyPatch) -> None:
    live = {"bidCount": 43, "highestBid": {"val": 6700}, "endTime": 1_796_900_000_000, "hasEnded": False}
    monkeypatch.setattr(server, "get_client", lambda: _FakeClient(_bids(5), live))
    result = asyncio.run(_tool_fn(server.get_lot_bid_history)(lot_id=5633434))
    assert result["bid_count"] == 43
    assert result["bids_returned"] == 5
    assert result["truncated"] is True
    assert "43" in result["note"] and "5" in result["note"]


def test_bid_history_complete_has_no_note(monkeypatch: pytest.MonkeyPatch) -> None:
    live = {"bidCount": 3, "highestBid": {"val": 102}, "endTime": 1_796_900_000_000, "hasEnded": False}
    monkeypatch.setattr(server, "get_client", lambda: _FakeClient(_bids(3), live))
    result = asyncio.run(_tool_fn(server.get_lot_bid_history)(lot_id=1))
    assert result["bids_returned"] == 3
    assert result["truncated"] is False
    assert "note" not in result


# ------------------------------------------------------- category names / ids (b), (c)


def test_category_names_english_only_for_en_us() -> None:
    assert localize_category_name(84, "Maschinen", "en_US") == "Machinery"
    assert localize_category_name(84, "Maschinen", "de_DE") == "Maschinen"


def test_category_name_unknown_id_keeps_upstream_name() -> None:
    assert localize_category_name(999999, "Etwas Neues", "en_US") == "Etwas Neues"
    assert localize_category_name(None, "", "en_US") == ""


def test_category_table_has_no_german_leftovers() -> None:
    assert len(CATEGORY_NAMES_EN) >= 60
    for cat_id, name in CATEGORY_NAMES_EN.items():
        assert name.strip(), cat_id
        assert not any(ch in name for ch in "äöüßÄÖÜ"), (cat_id, name)


# ------------------------------------------------------------- lot output (c), (d)


def _raw_lot(**over: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "lid": 5633434,
        "aid": 21375,
        "seq": 5,
        "ld": {"ti": {"de_DE": "Kantenschleifmaschine"}, "de": {"de_DE": "<p>Baujahr 2022</p>"}},
        "im": [
            f"https://aurena.s3.amazonaws.com/ja43/public/21375/5/29294411{i}/Foto_{i}.jpg" for i in range(12)
        ],
        "cat": 403,
        "bc": 43,
        "sp": 2800,
        "hib": {"val": 6700},
        "et": 1_796_900_000_000,
        "pim": [],
        "docs": {},
    }
    raw.update(over)
    return raw


def test_unknown_subcategory_still_exposes_category_id() -> None:
    lot = format_lot_summary(_raw_lot(), categories_map={84: "Machinery"})
    assert lot["category"] is None
    assert lot["category_id"] == 403


def test_known_category_has_name_and_id() -> None:
    lot = format_lot_summary(_raw_lot(cat=84), categories_map={84: "Machinery"})
    assert lot["category"] == "Machinery"
    assert lot["category_id"] == 84


def test_extra_details_have_no_duplicate_thumbnails_or_empty_keys() -> None:
    extra = format_lot_summary(_raw_lot(), include_extra_details=True)["extra"]
    assert "thumbnail_urls" not in extra
    assert "presigned_image_urls" not in extra
    assert "documents" not in extra
    assert len(extra["image_urls"]) == 12
    assert "image_urls_truncated" not in extra


def test_extra_details_keep_documents_and_presigned_when_present() -> None:
    raw = _raw_lot(pim=["https://example.invalid/a.jpg"], docs={"de_DE": ["x.pdf"]})
    extra = format_lot_summary(raw, include_extra_details=True)["extra"]
    assert extra["presigned_image_urls"] == ["https://example.invalid/a.jpg"]
    assert extra["documents"] == {"de_DE": ["x.pdf"]}


def test_max_image_urls_caps_list_and_flags_it() -> None:
    lot = format_lot_summary(_raw_lot(), include_extra_details=True, max_image_urls=8)
    assert len(lot["extra"]["image_urls"]) == 8
    assert lot["extra"]["image_urls_truncated"] is True
    assert lot["image_count"] == 12  # the real total is still reported


# ------------------------------------------------------------- auction preview (e)


def test_compact_lot_drops_images_and_repeated_auction_fields() -> None:
    lot = format_lot_summary(_raw_lot(), auction_title="Oberreiter GmbH")
    assert "primary_image_url" in lot and "auction_title" in lot
    compact = server._compact_lot(lot)
    for key in ("primary_image_url", "primary_thumbnail_url", "auction_title", "auction_id"):
        assert key not in compact
    assert compact["lot_id"] == 5633434
    assert compact["web_url"]
