"""Unit tests for pure Aurena models, URL slugification, and tax/fee calculations."""

from __future__ import annotations

from aurena_mcp.models import (
    build_auction_web_url,
    build_lot_web_url,
    build_search_web_url,
    calculate_lot_cost,
    epoch_ms_to_iso,
    extract_highest_bid,
    format_auction_summary,
    format_lot_summary,
    normalize_aurena_asset_url,
    slugify_aurena_uri,
    strip_html,
)


def test_normalize_aurena_asset_url() -> None:
    lot_raw = "https://aurena.s3.amazonaws.com/ja43/public/21582/207/298044478/Posten_Werkzeug.jpg"
    assert (
        normalize_aurena_asset_url(lot_raw, image_size="l")
        == "https://documents.bucket.prod.aurena.services/ja43/public/21582/207/298044478/Posten_Werkzeug_l.jpg"
    )
    assert (
        normalize_aurena_asset_url(lot_raw, image_size="m")
        == "https://documents.bucket.prod.aurena.services/ja43/public/21582/207/298044478/Posten_Werkzeug_m.jpg"
    )
    banner_raw = "https://aurena.s3.amazonaws.com/hkhv/public/auction/21372/32d3dac1_a.JPG"
    assert (
        normalize_aurena_asset_url(banner_raw, image_size="l")
        == "https://documents.bucket.prod.aurena.services/hkhv/public/auction/21372/32d3dac1_a.JPG"
    )
    pdf_raw = "https://aurena.s3.amazonaws.com/v3mm/public/auction/21505/doc/cat.pdf"
    assert (
        normalize_aurena_asset_url(pdf_raw)
        == "https://documents.bucket.prod.aurena.services/v3mm/public/auction/21505/doc/cat.pdf"
    )


def test_slugify_and_web_urls() -> None:
    assert slugify_aurena_uri("Rechner Acer AX VM6680G") == "Rechner_020Acer_020AX_020VM6680G"
    assert slugify_aurena_uri("Büro & Möbel") == "Buero_020_026_020Moebel"
    lot_url = build_lot_web_url(5706443, "Rechner Acer AX VM6680G")
    assert lot_url.startswith("https://www.aurena.at/posten/5706443/")
    auction_url = build_auction_web_url(21505, "Charity Auktion")
    assert auction_url.startswith("https://www.aurena.at/auktion/21505/")
    search_url = build_search_web_url(query="Werkzeug", provinces=["VIE", "NOE"], category_ids=[10])
    assert "keywords=Werkzeug" in search_url
    assert "p=VIE%2CNOE" in search_url
    assert "c=10" in search_url


def test_epoch_ms_and_html_strip() -> None:
    assert epoch_ms_to_iso(1796816820000) == "2026-12-09T11:47:00Z"
    assert epoch_ms_to_iso(None) is None
    cleaned = strip_html("<p>Hallo&nbsp;Welt</p><br/><ul><li>Punkt 1</li></ul>")
    assert "Hallo\xa0Welt" in cleaned or "Hallo Welt" in cleaned
    assert "- Punkt 1" in cleaned


def test_extract_highest_bid_handles_both_shapes() -> None:
    assert extract_highest_bid({"id": 1, "val": 120}) == 120.0
    assert extract_highest_bid({"id": 2, "value": 43000}) == 43000.0
    assert extract_highest_bid(None) is None


def test_calculate_lot_cost_eu_standard_and_differential() -> None:
    sales_map = {
        1: {"id": 1, "lotTax": 20, "langData": {"notes": {"de_DE": ""}}},
        8: {"id": 8, "lotTax": 0, "langData": {"notes": {"de_DE": "Differenzbesteuerung"}}},
    }
    fee_map = {
        1: {
            "id": 1,
            "auctionFees": [
                {"salesTaxCategoryId": 1, "auctionFee": 18},
                {"salesTaxCategoryId": 8, "auctionFee": 22},
            ],
        },
        2: {
            "id": 2,
            "auctionFees": [
                {"salesTaxCategoryId": 1, "auctionFee": 0},
            ],
        },
    }

    # Standard 20% VAT + 18% fee + 20% VAT on fee = 100 + 18 + 20 + 3.6 = 141.60
    std = calculate_lot_cost(
        100.0,
        tax_calc_algorithm="EU",
        sales_tax_category_id=1,
        auction_fee_category_id=1,
        sales_tax_categories=sales_map,
        auction_fee_categories=fee_map,
    )
    assert std.auction_fee_net_eur == 18.0
    assert std.lot_vat_eur == 20.0
    assert std.fee_vat_eur == 3.6
    assert std.total_gross_eur == 141.6

    # Differential taxation: 0% lot VAT, 22% fee, 20% VAT on fee = 100 + 22 + 0 + 4.4 = 126.40
    diff = calculate_lot_cost(
        100.0,
        tax_calc_algorithm="EU",
        sales_tax_category_id=8,
        auction_fee_category_id=1,
        sales_tax_categories=sales_map,
        auction_fee_categories=fee_map,
    )
    assert diff.lot_vat_eur == 0.0
    assert diff.fee_vat_eur == 4.4
    assert diff.total_gross_eur == 126.4
    assert diff.tax_note == "Differenzbesteuerung"

    # Zero-fee charity auction
    charity = calculate_lot_cost(
        100.0,
        tax_calc_algorithm="EU",
        sales_tax_category_id=1,
        auction_fee_category_id=2,
        sales_tax_categories=sales_map,
        auction_fee_categories=fee_map,
    )
    assert charity.auction_fee_net_eur == 0.0
    assert charity.total_gross_eur == 120.0


def test_format_lot_and_auction_summary() -> None:
    raw_lot = {
        "lid": 5706443,
        "aid": 21631,
        "seq": 419,
        "sp": 80,
        "bc": 3,
        "hib": {"id": 99, "val": 110},
        "et": 1797418362000,
        "he": False,
        "tca": "EU_S",
        "cat": 1,
        "im": ["https://aurena.s3.amazonaws.com/example.jpg"],
        "ld": {"ti": {"de_DE": "Rechner Acer AX"}, "de": {"de_DE": "<p>Core i5</p>"}, "ade": {}},
    }
    lot = format_lot_summary(raw_lot, categories_map={1: "EDV"}, include_extra_details=True)
    assert lot["lot_id"] == 5706443
    assert lot["effective_price_eur"] == 110.0
    assert lot["shipping_available"] is True
    assert lot["category"] == "EDV"
    assert lot["extra"]["description"] == "Core i5"

    raw_auction = {
        "auctionId": 21505,
        "statusId": 8,
        "lotCount": 60,
        "location": {"state": "SHIP", "city": "0", "countryCode": "AT"},
        "timeInfo": {"startingDate": 1796176800000, "endingDate": 1797361800000},
        "images": ["https://aurena.s3.amazonaws.com/banner.jpg"],
        "documents": {
            "de_DE": [
                {"name": "Auktionskatalog.pdf", "url": "https://aurena.s3.amazonaws.com/cat_at.pdf", "auctionRoom": "www.aurena.at"},
                {"name": "Auktionskatalog.pdf", "url": "https://aurena.s3.amazonaws.com/cat_de.pdf", "auctionRoom": "www.aurena.de"},
            ]
        },
        "langData": {"titles": {"de_DE": "Test Auktion"}, "shortDescriptions": {"de_DE": "Technik"}},
    }
    auction = format_auction_summary(raw_auction, available_lots_map={21505: 58})
    assert auction["status"] == "OPEN_FOR_BIDS"
    assert auction["available_lots"] == 58
    assert len(auction["documents"]) == 1
    assert auction["documents"][0]["url"] == "https://documents.bucket.prod.aurena.services/cat_at.pdf"
