"""Tests for query parsing, partial/excluded words, category names, auction exclusion and the leaner output.

The server tests run against FakeAurena, an in-memory stand-in for aurena.at's facade that reproduces the search
quirks measured on the live API: words match whole index tokens only, whitespace-separated words are ANDed, and
"-", "/", "+", "," inside a word split it into tokens that are ORed ("Mini-PC" = Mini OR PC).
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import pytest

from aurena_mcp import server
from aurena_mcp.client import AurenaAPIError, AurenaClient
from aurena_mcp.models import (
    PKG_ACTIVE_AUCTIONS,
    PKG_AUCTION_AVAILABLE_LOTS,
    PKG_AUCTION_FEE_CATEGORIES,
    PKG_AUCTION_STATUS,
    PKG_CATEGORIES_AND_BRANDS,
    PKG_ENDING_SOON_LOTS,
    PKG_FEATURED_LOTS,
    PKG_LOTS_BY_IDS,
    PKG_LOTS_LIVE_STATE,
    PKG_SALES_TAX_CATEGORIES,
    PKG_SEARCH_LOTS,
    PKG_TAX_CATEGORIES,
)
from aurena_mcp.search import (
    FEW_RESULTS_HINT,
    ZERO_RESULT_HINT,
    CategoryNameError,
    lot_matches,
    lot_tokens,
    name_matches,
    parse_query,
    resolve_category_names,
    result_hint,
)


def _tool_fn(tool: Any):
    return getattr(tool, "fn", tool)


# ------------------------------------------------------------------ query parsing


@pytest.mark.parametrize("text", ["Mini-PC", "Mini/PC", "Mini+PC", "Mini,PC", '"Mini PC"', "  mini   PC "])
def test_separators_split_words_so_they_are_anded(text: str) -> None:
    assert parse_query(text).upstream_query.lower() == "mini pc"


def test_underscore_dot_and_digit_comma_keep_a_word_together() -> None:
    assert parse_query("Mini_PC a.b 3,5 foo,bar").words == ["Mini_PC", "a.b", "3,5", "foo", "bar"]


def test_partial_and_excluded_words_stay_out_of_the_upstream_query() -> None:
    parsed = parse_query("Mini PC NUC* *BNH *7i3* -Wyse -Mini-Tower")
    assert parsed.upstream_query == "Mini PC"
    assert parsed.partial_labels == ["NUC*", "*BNH", "*7i3*"]
    assert parsed.exclude_labels == ["-Wyse", "-Mini-Tower"]
    assert parsed.needs_local
    assert parsed.fallback_query == "Mini PC NUC BNH 7i3"  # partial words as whole words, exclusions dropped


def test_plain_query_needs_no_local_work() -> None:
    parsed = parse_query("Drehbank")
    assert parsed.words == ["Drehbank"] and not parsed.needs_local


def test_punctuation_only_parses_to_nothing() -> None:
    parsed = parse_query(" - ** & ")
    assert parsed.upstream_query is None and not parsed.needs_local
    assert parse_query(None).upstream_query is None


# ------------------------------------------------------------------ local matching


def _tokens(title: str, desc: str = "") -> set[str]:
    return lot_tokens({"ld": {"ti": {"de_DE": title}, "de": {"de_DE": desc}}})


def test_partial_words_match_prefix_suffix_and_inside() -> None:
    tokens = _tokens("Mini PC Intel NUC7i3BNH")
    assert lot_matches(parse_query("NUC*"), tokens)
    assert lot_matches(parse_query("*BNH"), tokens)
    assert lot_matches(parse_query("*7i3*"), tokens)
    assert not lot_matches(parse_query("*NUC"), tokens)  # nothing ends with "nuc"
    assert not lot_matches(parse_query("BNH*"), tokens)  # nothing starts with "bnh"
    assert not lot_matches(parse_query("NUC5*"), tokens)


def test_matching_ignores_case_and_accents() -> None:
    tokens = _tokens("Gemälde Öl auf Leinwand")
    assert lot_matches(parse_query("gemalde*"), tokens)
    assert lot_matches(parse_query("*LEIN*"), tokens)
    assert lot_matches(parse_query("ol*"), tokens)


def test_description_counts_and_html_is_stripped() -> None:
    tokens = _tokens("Bürostuhl", "<p>mit <b>Mini</b>-Armlehne</p>")
    assert {"mini", "armlehne"} <= tokens
    assert "b" not in tokens and "p" not in tokens


def test_excluded_word_drops_a_lot_and_a_group_needs_all_its_words() -> None:
    mini_pc, mini_one = _tokens("Mini PC Wyse"), _tokens("PKW Mini One")
    assert not lot_matches(parse_query("mini* -Wyse"), mini_pc)
    assert lot_matches(parse_query("mini* -Wyse"), mini_one)
    assert lot_matches(parse_query("pkw* -Mini-PC"), mini_one)  # only "mini", not "pc": kept
    assert not lot_matches(parse_query("pc* -Mini-PC"), mini_pc)


# ------------------------------------------------------------------ category names

CATS = [
    {"id": 1, "names": {"de_DE": "Computer & Netzwerk"}},
    {"id": 5, "names": {"de_DE": "Fahrzeuge"}},
    {"id": 6, "names": {"de_DE": "Fahrzeugzubehör & Ersatzteile"}},
    {"id": 84, "names": {"de_DE": "Maschinen"}},
]


def test_category_names_resolve_in_german_and_english() -> None:
    ids, resolved = resolve_category_names(["computers", "Maschinen"], CATS, "en_US")
    assert ids == [1, 84]
    assert resolved["computers"] == [{"id": 1, "name": "Computers & Networking"}]
    assert resolve_category_names(["netzwerk"], CATS)[0] == [1]


def test_partial_category_name_uses_every_hit_but_an_exact_name_wins() -> None:
    assert resolve_category_names(["fahrzeug"], CATS)[0] == [5, 6]
    longer = [*CATS, {"id": 999, "names": {"de_DE": "Maschinenbau"}}]
    assert resolve_category_names(["Maschinen"], longer)[0] == [84]


def test_unknown_category_name_suggests_close_matches() -> None:
    with pytest.raises(CategoryNameError) as err:
        resolve_category_names(["Compuuter"], CATS)
    message = str(err.value)
    assert "No category matches 'Compuuter'" in message
    assert "Computer & Netzwerk" in message and "list_categories_and_brands" in message


def test_blank_category_names_are_ignored() -> None:
    assert resolve_category_names(["  ", ""], CATS) == ([], {})


def test_name_matches_for_lookups() -> None:
    assert name_matches("comput", ["Computer & Netzwerk"])
    assert name_matches("VIE", ["VIE", "Wien (Vienna)"])
    assert not name_matches("xyz", ["Computer & Netzwerk"])
    assert not name_matches("  ", ["Computer"])


def test_result_hint_only_for_whole_word_searches_with_few_results() -> None:
    plain = parse_query("nuc")
    assert result_hint(plain, 0) == ZERO_RESULT_HINT
    assert result_hint(plain, 1) == FEW_RESULTS_HINT
    assert result_hint(plain, 6) is None
    assert result_hint(parse_query("nuc*"), 0) is None  # already a partial search
    assert result_hint(parse_query(None), 0) is None
    assert result_hint(plain, None) is None


# ------------------------------------------------------------------ fake upstream

_TOKEN = re.compile(r"\w+(?:[.']\w+)*")


def _make_lot(lid: int, aid: int, title: str, *, cat: int = 1, desc: str = "", brand: int | None = None) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "lid": lid,
        "aid": aid,
        "seq": lid,
        "cat": cat,
        "sp": 100,
        "bc": 0,
        "et": 1_800_000_000_000,
        "ld": {"ti": {"de_DE": title}, "de": {"de_DE": f"<p>{desc}</p>" if desc else ""}},
        "im": [f"https://aurena.s3.amazonaws.com/ja43/public/{aid}/{lid}/1/Foto_{i}.jpg" for i in range(3)],
    }
    if brand is not None:
        raw["brd"] = brand
    return raw


def _dataset() -> list[dict[str, Any]]:
    lots = [
        _make_lot(1, 10, "Mini PC Zotac"),
        _make_lot(2, 10, "Mini PC Wyse VX0"),
        _make_lot(3, 11, "Mini PC Intel NUC7i3BNH", brand=7),
        _make_lot(4, 11, "Mini PC Intel NUC5i3RYK"),
        _make_lot(5, 12, "Intel NUC Barebone"),
        _make_lot(6, 12, "PKW Mini One", cat=5),
        _make_lot(7, 12, "Gaming PC"),
        _make_lot(8, 12, "Bürostuhl", desc="Mini Schreibtisch dazu"),
    ]
    # 130 more "Mini PC" lots so that the pool spans two upstream pages of 96
    lots += [_make_lot(100 + i, 10 + i % 3, f"Mini PC Filler {i}") for i in range(130)]
    return lots


_AUCTIONS = [
    {
        "auctionId": aid,
        "statusId": 8,
        "lotCount": 50,
        "langData": {"titles": {"de_DE": f"Auktion {aid}"}},
        "location": {"state": "VIE", "city": "Wien"},
        "timeInfo": {"endingDate": 1_800_000_000_000},
    }
    for aid in (10, 11, 12)
]
_CATEGORIES = {
    "categories": [
        {"id": 1, "lots": 137, "names": {"de_DE": "Computer & Netzwerk"}},
        {"id": 5, "lots": 1, "names": {"de_DE": "Fahrzeuge"}},
        {"id": 84, "lots": 3, "names": {"de_DE": "Maschinen"}},
    ],
    "brands": [
        {"id": 7, "lots": 1, "names": {"de_DE": "Intel"}},
        {"id": 201, "lots": 69, "names": {"de_DE": "Adidas"}},
    ],
}


class FakeAurena:
    """In-memory aurena.at facade. Records every request in ``payloads``."""

    def __init__(self, lots: list[dict[str, Any]]) -> None:
        self.lots = lots
        self.payloads: list[tuple[str, dict[str, Any]]] = []

    @property
    def searches(self) -> list[dict[str, Any]]:
        return [p for pid, p in self.payloads if pid == PKG_SEARCH_LOTS]

    @staticmethod
    def _matches(lot: dict[str, Any], query: str | None) -> bool:
        if not query:
            return True
        text = lot["ld"]["ti"]["de_DE"] + " " + re.sub(r"<[^>]+>", " ", lot["ld"]["de"]["de_DE"])
        tokens = set(_TOKEN.findall(text.lower()))
        for term in query.split():  # whitespace: every word must match
            parts = [p for p in re.split(r"[-/+,]", term.lower().strip("*")) if p]
            if not any(part in tokens for part in parts):  # inside a word: any part; whole tokens only
                return False
        return True

    def _search(self, payload: dict[str, Any]) -> dict[str, Any]:
        flt = payload.get("filter") or {}
        auctions = set(flt.get("auctions") or [])
        categories = {path[0] for path in (flt.get("categories") or [])}
        hits = [
            lot
            for lot in self.lots
            if self._matches(lot, payload.get("query"))
            and (not auctions or lot["aid"] in auctions)
            and (not categories or lot["cat"] in categories)
        ]
        offset, limit = payload.get("offset", 0), payload.get("limit", 24)
        return {
            "elementCount": len(hits),
            "offset": offset,
            "limit": limit,
            "items": hits[offset : offset + limit],
            "filter": {
                "auctions": sorted({lot["aid"] for lot in hits}),
                "brands": [],
                "provinces": [],
                "categories": [],
            },
        }

    async def call_package(self, package_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        self.payloads.append((package_id, payload))
        if package_id == PKG_SEARCH_LOTS:
            return self._search(payload)
        if package_id == PKG_ACTIVE_AUCTIONS:
            return {"items": _AUCTIONS}
        if package_id == PKG_CATEGORIES_AND_BRANDS:
            return _CATEGORIES
        if package_id == PKG_AUCTION_AVAILABLE_LOTS:
            return {"items": [{"id": a["auctionId"], "availableLots": 5} for a in _AUCTIONS]}
        if package_id == PKG_AUCTION_STATUS:
            return {"statusId": 8}
        if package_id in (PKG_ENDING_SOON_LOTS, PKG_FEATURED_LOTS):
            return {"items": self.lots[: payload.get("limit", 24)]}
        if package_id == PKG_LOTS_BY_IDS:
            return {"items": [lot for lot in self.lots if lot["lid"] in payload["ids"]]}
        if package_id == PKG_LOTS_LIVE_STATE:
            return {"items": []}
        if package_id in (PKG_TAX_CATEGORIES, PKG_SALES_TAX_CATEGORIES, PKG_AUCTION_FEE_CATEGORIES):
            return {"items": []}
        raise AssertionError(f"unexpected package {package_id}")


class _FakeClient(AurenaClient):
    def __init__(self, fake: FakeAurena) -> None:
        super().__init__()
        self._fake = fake

    async def call_package(self, package_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self._fake.call_package(package_id, payload)


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch):
    fake = FakeAurena(_dataset())
    client = _FakeClient(fake)
    monkeypatch.setattr(server, "get_client", lambda: client)
    fake.client = client  # type: ignore[attr-defined]
    yield fake
    asyncio.run(client.aclose())


def _search(**kwargs: Any) -> dict[str, Any]:
    return asyncio.run(_tool_fn(server.search_lots)(**kwargs))


def _titles(result: dict[str, Any]) -> list[str]:
    return [lot["title"] for lot in result["lots"]]


# ------------------------------------------------------------------ search: normalised query


def test_hyphenated_query_is_searched_as_separate_anded_words(upstream: FakeAurena) -> None:
    # The upstream quirk the fake reproduces: "Mini-PC" alone would be Mini OR PC.
    assert upstream._search({"query": "Mini-PC", "limit": 1})["elementCount"] == 137
    result = _search(query="Mini-PC", limit=1)
    assert result["total_matches"] == 134  # lots 1-4 plus the 130 fillers contain both words
    assert result["query_used"] == "Mini PC"
    assert upstream.searches[-1]["query"] == "Mini PC"


def test_query_used_is_left_out_when_nothing_was_rewritten(upstream: FakeAurena) -> None:
    result = _search(query="Mini PC", limit=1)
    assert "query_used" not in result and result["total_matches"] == 134


# ------------------------------------------------------------------ search: partial and excluded words


def test_partial_word_scans_all_pages_and_filters_locally(upstream: FakeAurena) -> None:
    result = _search(query="Mini PC NUC*")
    assert sorted(_titles(result)) == ["Mini PC Intel NUC5i3RYK", "Mini PC Intel NUC7i3BNH"]
    assert result["total_matches"] == 2
    assert result["local_filter"] == {"partial": ["NUC*"], "scanned": 134}
    assert result["query_used"] == "Mini PC"
    assert "notice" not in result
    # probe (limit 1) + the 2 pages of the pool; nothing is sent upstream for the partial word
    assert [p["limit"] for p in upstream.searches] == [1, 96, 96]
    assert all(p["query"] == "Mini PC" for p in upstream.searches)
    assert {a["auction_id"] for a in result["facets"]["matching_auctions"]} == {11}
    assert result["facets"]["brands"] == [{"id": 7, "name": "Intel", "lots": 1}]


def test_local_results_are_paged_by_offset_and_limit(upstream: FakeAurena) -> None:
    first = _search(query="Mini PC NUC*", limit=1, offset=0)
    second = _search(query="Mini PC NUC*", limit=1, offset=1)
    assert first["total_matches"] == second["total_matches"] == 2
    assert len(first["lots"]) == len(second["lots"]) == 1
    assert first["lots"][0]["lot_id"] != second["lots"][0]["lot_id"]
    assert second["offset"] == 1


def test_partial_word_plus_category_filter_finds_nuc_model_numbers(upstream: FakeAurena) -> None:
    result = _search(query="NUC*", category_names=["computers"])
    assert sorted(l["lot_id"] for l in result["lots"]) == [3, 4, 5]
    assert result["local_filter"]["scanned"] == 137  # the whole Computers category, no whole word needed
    assert upstream.searches[0]["filter"]["categories"] == [[1]]


def test_excluded_word_is_removed_locally(upstream: FakeAurena) -> None:
    result = _search(query="Mini PC -Wyse", limit=96)
    assert result["total_matches"] == 133
    assert "Mini PC Wyse VX0" not in _titles(result)
    assert result["local_filter"] == {"exclude": ["-Wyse"], "scanned": 134}


def test_pool_too_large_falls_back_to_whole_words_and_says_so(
    upstream: FakeAurena, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "MAX_SCAN_LOTS", 50)
    result = _search(query="Mini PC NUC* -Wyse")
    assert "local_filter" not in result
    assert "Local matching skipped" in result["notice"] and "134" in result["notice"]
    assert "NUC*" in result["notice"] and "-Wyse" in result["notice"]
    assert result["query_used"] == "Mini PC NUC"
    assert result["total_matches"] == 0  # no title has the whole word "nuc" together with "mini" and "pc"
    assert [p["limit"] for p in upstream.searches] == [1, 20]  # probe + the one fallback search, no scan


def test_whole_word_nuc_finds_only_the_exact_token_and_hints_at_partial_search(upstream: FakeAurena) -> None:
    result = _search(query="NUC")
    assert _titles(result) == ["Intel NUC Barebone"]
    assert "NUC*" in result["hint"]


def test_zero_results_get_a_hint_and_big_results_do_not(upstream: FakeAurena) -> None:
    assert _search(query="nuc7")["hint"] == ZERO_RESULT_HINT
    assert "hint" not in _search(query="Mini PC", limit=1)


# ------------------------------------------------------------------ search: filters


def test_category_names_become_category_ids(upstream: FakeAurena) -> None:
    result = _search(query="Mini PC", category_names=["computers"], language="en_US", limit=1)
    assert upstream.searches[0]["filter"]["categories"] == [[1]]
    assert result["categories_resolved"] == {"computers": [{"id": 1, "name": "Computers & Networking"}]}


def test_category_names_combine_with_category_ids(upstream: FakeAurena) -> None:
    _search(category_names=["fahrzeuge"], category_ids=[84], limit=1)
    assert upstream.searches[0]["filter"]["categories"] == [[84], [5]]


def test_unknown_category_name_is_an_error_with_suggestions(upstream: FakeAurena) -> None:
    with pytest.raises(AurenaAPIError) as err:
        _search(category_names=["Compuuter"])
    assert "Did you mean" in str(err.value)
    assert not upstream.searches  # failed before any search was sent


def test_exclude_auction_ids_searches_the_other_auctions_with_exact_counts(upstream: FakeAurena) -> None:
    everything = _search(query="Mini PC", limit=1)["total_matches"]
    in_auction_10 = sum(1 for lot in upstream.lots if lot["aid"] == 10 and FakeAurena._matches(lot, "Mini PC"))
    result = _search(query="Mini PC", exclude_auction_ids=[10], limit=96)
    assert result["total_matches"] == everything - in_auction_10
    assert len(result["lots"]) == result["total_matches"]
    assert all(lot["auction_id"] != 10 for lot in result["lots"])
    assert upstream.searches[-1]["filter"]["auctions"] == [11, 12]
    assert "search_web_url" not in result  # an exclusion cannot be expressed as an aurena.at link


def test_exclude_auction_ids_is_subtracted_from_an_explicit_include_list_without_a_probe(upstream: FakeAurena) -> None:
    result = _search(query="Mini PC", auction_ids=[10, 11], exclude_auction_ids=[10], limit=96)
    assert {lot["auction_id"] for lot in result["lots"]} == {11}
    assert len(upstream.searches) == 1 and upstream.searches[0]["filter"]["auctions"] == [11]


def test_excluding_every_matching_auction_returns_an_empty_result(upstream: FakeAurena) -> None:
    result = _search(query="Zotac", exclude_auction_ids=[10])
    assert result["total_matches"] == 0 and result["lots"] == []
    assert "excluded auction" in result["notice"]
    assert len(upstream.searches) == 1  # only the probe


def test_exclusion_also_applies_to_the_local_scan(upstream: FakeAurena) -> None:
    # both NUC lots (3 and 4) are in auction 11, so nothing is left once it is excluded
    pool = sum(1 for lot in upstream.lots if lot["aid"] != 11 and FakeAurena._matches(lot, "Mini PC"))
    result = _search(query="Mini PC NUC*", exclude_auction_ids=[11])
    assert result["total_matches"] == 0
    assert result["local_filter"]["scanned"] == pool


def test_client_auction_ids_excluding_probes_once(upstream: FakeAurena) -> None:
    client = upstream.client  # type: ignore[attr-defined]
    ids = asyncio.run(client.auction_ids_excluding([11], query="Mini PC"))
    assert ids == [10, 12]
    assert len(upstream.searches) == 1 and upstream.searches[0]["limit"] == 1
    assert asyncio.run(client.auction_ids_excluding([11], auction_ids=[11])) == []
    assert len(upstream.searches) == 1  # an explicit include list needs no probe


# ------------------------------------------------------------------ lean output


def test_lots_have_no_image_urls_and_no_null_values_by_default(upstream: FakeAurena) -> None:
    lots = _search(query="Mini PC", limit=5)["lots"]
    assert lots
    for lot in lots:
        assert "primary_image_url" not in lot and "primary_thumbnail_url" not in lot
        assert all(value is not None for value in lot.values())
        assert lot["image_count"] == 3 and lot["web_url"]


def test_include_images_adds_one_url_per_lot(upstream: FakeAurena) -> None:
    lot = _search(query="Zotac", include_images=True)["lots"][0]
    assert lot["primary_image_url"].endswith("Foto_0_l.jpg")
    assert "primary_thumbnail_url" not in lot


def test_extra_details_keep_the_image_list_but_drop_empty_values(upstream: FakeAurena) -> None:
    lot = _search(query="Zotac", include_extra_details=True)["lots"][0]
    assert len(lot["extra"]["image_urls"]) == 3
    assert all(value is not None for value in lot["extra"].values())
    assert "primary_image_url" not in lot


def test_highlight_lots_follow_the_same_image_rule(upstream: FakeAurena) -> None:
    def run(**kwargs: Any) -> dict[str, Any]:
        return asyncio.run(_tool_fn(server.list_highlight_lots)(**kwargs))

    lean = run(limit=3)
    assert lean["count"] == 3
    assert all("primary_image_url" not in lot and "primary_thumbnail_url" not in lot for lot in lean["lots"])
    with_images = run(limit=3, include_images=True)
    assert all("primary_image_url" in lot and "primary_thumbnail_url" not in lot for lot in with_images["lots"])


# ------------------------------------------------------------------ auction details and lot details


def test_auction_details_have_no_lot_preview_unless_asked(upstream: FakeAurena) -> None:
    details = asyncio.run(_tool_fn(server.get_auction_details)(auction_id=10))
    assert "lots_preview" not in details
    assert details["title"] == "Auktion 10" and details["web_url"]
    assert not upstream.searches  # no lot search at all


def test_lots_preview_returns_that_many_compact_lots(upstream: FakeAurena) -> None:
    details = asyncio.run(_tool_fn(server.get_auction_details)(auction_id=10, lots_preview=3))
    preview = details["lots_preview"]
    assert [lot["lot_id"] for lot in preview] == [1, 2, 100]
    dropped = {"primary_image_url", "primary_thumbnail_url", "auction_id", "auction_title"}
    assert all(not (dropped & lot.keys()) for lot in preview)
    assert upstream.searches[-1]["limit"] == 3 and upstream.searches[-1]["filter"]["auctions"] == [10]


def test_auction_resource_does_not_embed_lot_previews(upstream: FakeAurena) -> None:
    text = asyncio.run(_tool_fn(server.resource_auction)(auction_id=10))
    assert "lots_preview" not in json.loads(text)
    assert not upstream.searches


def test_lot_details_do_not_repeat_the_photos_as_primary_urls(upstream: FakeAurena) -> None:
    lot = asyncio.run(_tool_fn(server.get_lot_details)(lot_ids=[3]))["lots"][0]
    assert "primary_image_url" not in lot and "primary_thumbnail_url" not in lot
    assert len(lot["extra"]["image_urls"]) == 3
    assert all(value is not None for value in lot["extra"].values())
    assert lot["cost_estimate_at_current_price"]["total_gross_eur"] > 100


def test_lot_details_can_still_embed_the_first_photo(upstream: FakeAurena, monkeypatch: pytest.MonkeyPatch) -> None:
    fetched: list[str] = []

    async def fake_fetch(url: str, *, image_size: str | None = None) -> tuple[bytes, str]:
        fetched.append(url)
        return b"fake-image-bytes", "png"

    monkeypatch.setattr(upstream.client, "fetch_image_bytes", fake_fetch)  # type: ignore[attr-defined]
    res = asyncio.run(_tool_fn(server.get_lot_details)(lot_ids=[3], include_primary_image=True))
    assert fetched and fetched[0].endswith("Foto_0_l.jpg")
    assert [block.type for block in res.content] == ["text", "image"]


# ------------------------------------------------------------------ category / brand lookup


def test_category_and_brand_lookup_by_name(upstream: FakeAurena) -> None:
    def run(**kwargs: Any) -> dict[str, Any]:
        return asyncio.run(_tool_fn(server.list_categories_and_brands)(**kwargs))

    everything = run()
    assert (len(everything["categories"]), len(everything["brands"]), len(everything["provinces"])) == (3, 2, 12)
    assert "query" not in everything
    found = run(query="comput")
    assert [c["id"] for c in found["categories"]] == [1]
    assert found["brands"] == [] and found["provinces"] == [] and found["query"] == "comput"
    assert [b["id"] for b in run(query="adi")["brands"]] == [201]
    assert [p["code"] for p in run(query="vienna")["provinces"]] == ["VIE"]
    assert [c["name"] for c in run(query="computers", language="en_US")["categories"]] == ["Computers & Networking"]
