"""Pure models, enums, URL builders, and cost calculation helpers for aurena.at."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from html import unescape
from typing import Any, Literal
from urllib.parse import quote, urlencode

from pydantic import BaseModel, Field

AURENA_API_BASE = "https://webplatform-facade.cluster.prod.aurena.services/api/v1/package"
AURENA_WEB_BASE = "https://www.aurena.at"
AURENA_ASSETS_BASE = "https://documents.bucket.prod.aurena.services"
DEFAULT_AUCTION_ROOM = "www.aurena.at"
_LEGACY_S3_HOSTS = (
    "https://aurena.s3.amazonaws.com",
    "https://aurena.s3.eu-central-1.amazonaws.com",
)


def normalize_aurena_asset_url(
    url: str | None,
    *,
    image_size: Literal["s", "m", "l"] | None = None,
) -> str | None:
    """Rewrite legacy S3 URLs to Aurena's live CDN host and optional lot image size suffix."""
    if not url:
        return None
    normalized = url.strip()
    for legacy_host in _LEGACY_S3_HOSTS:
        if normalized.startswith(legacy_host):
            normalized = AURENA_ASSETS_BASE + normalized[len(legacy_host) :]
            break

    if image_size is not None:
        # Lot images end with e.g. /Name.jpg without _a/_s/_m/_l suffix; auction banners end with _a.JPG
        m = re.match(r"^(https://[^?#]+?)(_[asml])?(\.(?:jpe?g|png|webp))(\?.*)?$", normalized, flags=re.IGNORECASE)
        if m:
            stem, existing_suffix, ext, qs = m.groups()
            if existing_suffix is None or existing_suffix.lower() in ("_s", "_m", "_l"):
                normalized = f"{stem}_{image_size}{ext}{qs or ''}"
    return normalized

# Verified package IDs from aurena.at webplatform-facade
PKG_ACTIVE_AUCTIONS = "180210963"
PKG_COMPLETED_AUCTIONS = "872765433"
PKG_AUCTION_STATUS = "910593401"
PKG_AUCTION_AVAILABLE_LOTS = "2470429769"
PKG_CATEGORIES_AND_BRANDS = "3624555624"
PKG_SEARCH_LOTS = "2485524364"
PKG_ENDING_SOON_LOTS = "255333951"
PKG_FEATURED_LOTS = "260527468"
PKG_LOTS_BY_IDS = "762574881"
PKG_LOTS_LIVE_STATE = "656517626"
PKG_LOT_BID_HISTORY = "4171160422"
PKG_TAX_CATEGORIES = "222506942"
PKG_SALES_TAX_CATEGORIES = "2203840133"
PKG_AUCTION_FEE_CATEGORIES = "934722162"

AUCTION_STATUS_LABELS: dict[int, str] = {
    1: "RELEASE_PENDING",
    2: "RELEASED",
    3: "UPCOMING",  # PUBLISHED
    4: "PAUSED",
    5: "WITHDRAWN",
    6: "ENDING_SOON",  # PUBLISHED_ENDING
    7: "COMPLETED_PUBLIC",  # PUBLISHED_COMPLETED
    8: "OPEN_FOR_BIDS",  # PUBLISHED_OPEN_FOR_BIDS
    9: "COMPLETED",
    10: "DELETED",
    11: "PUBLISH_IN_PROGRESS",
    12: "PUBLISH_IN_PROGRESS_PICTURE_PUBLIC",
    13: "PUBLISH_IN_PROGRESS_SEARCH_INDEX_BUILD",
}

AUCTION_STATUS_FILTER_MAP: dict[str, set[int]] = {
    "open": {8},
    "ending": {6},
    "live": {6, 8},
    "upcoming": {3},
    "paused": {4},
    "completed": {7, 9},
    "all_active": {3, 4, 6, 8},
}

PROVINCE_NAMES: dict[str, str] = {
    "VIE": "Wien (Vienna)",
    "NOE": "Niederösterreich (Lower Austria)",
    "OOE": "Oberösterreich (Upper Austria)",
    "STMK": "Steiermark (Styria)",
    "KTN": "Kärnten (Carinthia)",
    "SBG": "Salzburg",
    "TIR": "Tirol (Tyrol)",
    "VBG": "Vorarlberg",
    "BGL": "Burgenland",
    "SHIP": "Versand (Shipping Available)",
    "GER": "Deutschland (Germany)",
    "SWZ": "Schweiz (Switzerland)",
}

TRANSACTION_STATUS_LABELS: dict[int, str] = {
    1: "INIT",
    2: "ACTIVE",
    3: "RESERVED",
    4: "SOLD",
    5: "NOT_SOLD",
    6: "CANCELLED",
    7: "PAID",
    8: "WITHDRAWN",
    9: "ACTIVE_BIDS",
}

SortField = Literal["END_TIME", "PRICE", "BID_COUNT", "LOT_SEQUENCE"]
SortOrder = Literal["ASC", "DESC"]
LanguageCode = Literal["de_DE", "en_US"]


def slugify_aurena_uri(text: str) -> str:
    """Replicate aurena.at parseStringToURIString: latinize and encode non-alnum as _XX."""
    if not text:
        return "item"
    # Replace German umlauts/eszett before ASCII normalization
    replacements = {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "Ä": "Ae",
        "Ö": "Oe",
        "Ü": "Ue",
        "ß": "ss",
    }
    normalized = text
    for src, dst in replacements.items():
        normalized = normalized.replace(src, dst)
    normalized = (
        unicodedata.normalize("NFKD", normalized)
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    encoded = quote(normalized, safe="-_.~")
    # Convert %XX sequences to _0XX style or clean underscores matching aurena URLs
    return re.sub(r"%([0-9A-Fa-f]{2})", r"_0\1", encoded) or "item"


def build_lot_web_url(lot_id: int, title: str = "") -> str:
    slug = slugify_aurena_uri(title)
    return f"{AURENA_WEB_BASE}/posten/{lot_id}/{slug}"


def build_auction_web_url(auction_id: int, title: str = "") -> str:
    slug = slugify_aurena_uri(title)
    return f"{AURENA_WEB_BASE}/auktion/{auction_id}/{slug}"


def build_search_web_url(
    query: str | None = None,
    auction_ids: list[int] | None = None,
    category_ids: list[int] | None = None,
    brand_ids: list[int] | None = None,
    provinces: list[str] | None = None,
) -> str:
    params: dict[str, str] = {}
    if query:
        params["keywords"] = query
    if auction_ids:
        params["a"] = ",".join(str(x) for x in auction_ids)
    if category_ids:
        params["c"] = ",".join(str(x) for x in category_ids)
    if brand_ids:
        params["b"] = ",".join(str(x) for x in brand_ids)
    if provinces:
        params["p"] = ",".join(provinces)
    if not params:
        return f"{AURENA_WEB_BASE}/suche"
    return f"{AURENA_WEB_BASE}/suche?{urlencode(params)}"


def epoch_ms_to_iso(ms: int | float | None) -> str | None:
    if ms is None:
        return None
    try:
        dt = datetime.fromtimestamp(float(ms) / 1000.0, tz=timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    except (ValueError, OSError, OverflowError):
        return None


def strip_html(html_text: str | None) -> str:
    if not html_text:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", html_text, flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<li[^>]*>", "\n- ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


# aurena.at only publishes German category names: the category list returns German text even
# when en_US is requested (the key just echoes the requested language). These English names are
# our own translation of the top-level category ids; unknown ids (and every other language) keep
# the upstream name.
CATEGORY_NAMES_EN: dict[int, str] = {
    1: "Computers & Networking",
    2: "Printers & Scanners",
    4: "Vehicle Trailers & Bodies",
    5: "Vehicles",
    6: "Vehicle Accessories & Spare Parts",
    7: "Measuring, Testing & Inspection",
    8: "Forklifts & Material Handling",
    9: "Telephony & Accessories",
    10: "Tools",
    79: "Miscellaneous",
    81: "Agricultural Machinery",
    83: "Construction Machinery",
    84: "Machinery",
    85: "Machining Centers",
    86: "Generators",
    87: "Workshop Equipment",
    88: "Cranes & Lifting Equipment",
    89: "Construction Site Equipment",
    90: "Lamps & Floodlights",
    91: "Point-of-Sale Systems",
    93: "Bathroom & Sanitary",
    95: "Air Conditioning, Heating & Drying",
    96: "Compressors, Pumps & Filters",
    97: "Hardware",
    98: "Electrical & Solar",
    99: "Electronics & Hi-Fi",
    100: "Photo & Video",
    101: "Storage & Warehousing",
    102: "Ladders & Scaffolding",
    103: "Windows, Gates, Stairs & Fences",
    104: "Cleaning",
    105: "Kitchen & Household",
    106: "Household Appliances",
    107: "Food",
    108: "Furniture & Home Furnishings",
    109: "Office & Stationery",
    110: "Safety & Fire Protection",
    111: "Building Materials",
    112: "Chemicals",
    113: "Garden & Outdoor",
    114: "Clothing & Accessories",
    115: "Antiques & Collectibles",
    116: "Books, Movies & Music",
    117: "Toys",
    118: "Baby & Kids",
    119: "Sports Equipment",
    120: "Pet Supplies",
    121: "Floor & Wall Coverings",
    122: "Health & Medicine",
    123: "Medical Technology",
    124: "Event Technology",
    126: "Beauty & Wellness",
    394: "Leisure & Craft Supplies",
    409: "Food Technology",
    410: "Extraction Systems",
    431: "Advertising Equipment",
    445: "Containers & Skips",
    447: "Catering Equipment",
    462: "Consumables",
    468: "Connecting & Fastening Materials",
    481: "Textile Manufacturing",
    503: "Vouchers",
    504: "Real Estate",
    505: "Aircraft Accessories",
}


def localize_category_name(cat_id: int | None, upstream_name: str, language: str = "de_DE") -> str:
    """English name for known top-level categories when en_US is requested, else the upstream name."""
    if language == "en_US" and cat_id is not None:
        return CATEGORY_NAMES_EN.get(int(cat_id), upstream_name)
    return upstream_name


def pick_localized(mapping: dict[str, Any] | None, language: str = "de_DE") -> str:
    if not isinstance(mapping, dict) or not mapping:
        return ""
    for key in (language, "de_DE", "en_US"):
        val = mapping.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for val in mapping.values():
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def extract_highest_bid(raw_hib: dict[str, Any] | None) -> float | None:
    if not isinstance(raw_hib, dict):
        return None
    val = raw_hib.get("val")
    if val is None:
        val = raw_hib.get("value")
    return float(val) if val is not None else None


class CostBreakdown(BaseModel):
    hammer_price_eur: float
    auction_fee_pct: float
    auction_fee_net_eur: float
    lot_vat_pct: float
    lot_vat_eur: float
    fee_vat_pct: float
    fee_vat_eur: float
    total_gross_eur: float
    tax_mode: str
    tax_note: str | None = None


def calculate_lot_cost(
    bid_amount_eur: float,
    *,
    tax_calc_algorithm: str = "EU",
    tax_category_id: int | None = None,
    sales_tax_category_id: int | None = None,
    auction_fee_category_id: int | None = None,
    tax_categories: dict[int, dict[str, Any]] | None = None,
    sales_tax_categories: dict[int, dict[str, Any]] | None = None,
    auction_fee_categories: dict[int, dict[str, Any]] | None = None,
    language: str = "de_DE",
) -> CostBreakdown:
    """Compute buyer's premium (Auktionsgebühr), VAT, and gross total for a bid."""
    tax_categories = tax_categories or {}
    sales_tax_categories = sales_tax_categories or {}
    auction_fee_categories = auction_fee_categories or {}

    lot_vat_pct = 20.0
    auction_fee_pct = 18.0
    fee_vat_pct = 20.0
    tax_note: str | None = None

    if tax_calc_algorithm in ("EU", "EU_S") and sales_tax_category_id is not None:
        st_row = sales_tax_categories.get(sales_tax_category_id)
        if st_row:
            lot_vat_pct = float(st_row.get("lotTax", 20.0))
            note = pick_localized(st_row.get("langData", {}).get("notes"), language)
            if note:
                tax_note = note
        if auction_fee_category_id is not None:
            af_row = auction_fee_categories.get(auction_fee_category_id)
            if af_row:
                for entry in af_row.get("auctionFees", []):
                    if entry.get("salesTaxCategoryId") == sales_tax_category_id:
                        auction_fee_pct = float(entry.get("auctionFee", 18.0))
                        break
        # Standard fee VAT matches country VAT or 20% in Austria when lot VAT is 0 (differential taxation)
        fee_vat_pct = 20.0 if lot_vat_pct == 0.0 else lot_vat_pct
    elif tax_category_id is not None and tax_category_id in tax_categories:
        tc_row = tax_categories[tax_category_id]
        lot_vat_pct = float(tc_row.get("lotTax", 20.0))
        auction_fee_pct = float(tc_row.get("auctionFee", 15.0))
        if tc_row.get("auctionFeeTaxDivergent") and tc_row.get("auctionFeeTax") is not None:
            fee_vat_pct = float(tc_row["auctionFeeTax"])
        else:
            fee_vat_pct = 20.0 if lot_vat_pct == 0.0 else lot_vat_pct
        note = pick_localized(tc_row.get("langData", {}).get("notes"), language)
        if note:
            tax_note = note

    fee_net = round(bid_amount_eur * (auction_fee_pct / 100.0), 2)
    lot_vat = round(bid_amount_eur * (lot_vat_pct / 100.0), 2)
    fee_vat = round(fee_net * (fee_vat_pct / 100.0), 2)
    total = round(bid_amount_eur + fee_net + lot_vat + fee_vat, 2)

    return CostBreakdown(
        hammer_price_eur=round(bid_amount_eur, 2),
        auction_fee_pct=auction_fee_pct,
        auction_fee_net_eur=fee_net,
        lot_vat_pct=lot_vat_pct,
        lot_vat_eur=lot_vat,
        fee_vat_pct=fee_vat_pct,
        fee_vat_eur=fee_vat,
        total_gross_eur=total,
        tax_mode=tax_calc_algorithm,
        tax_note=tax_note,
    )


def format_lot_summary(
    raw: dict[str, Any],
    *,
    language: str = "de_DE",
    categories_map: dict[int, str] | None = None,
    brands_map: dict[int, str] | None = None,
    auction_title: str | None = None,
    include_extra_details: bool = False,
    max_image_urls: int | None = None,
) -> dict[str, Any]:
    lid = int(raw["lid"])
    aid = int(raw.get("aid") or 0)
    ld = raw.get("ld") or {}
    title = pick_localized(ld.get("ti"), language) or f"Posten {raw.get('seq', lid)}"
    raw_images = raw.get("im") or []
    images_large = [normalize_aurena_asset_url(u, image_size="l") or u for u in raw_images]
    images_thumb = [normalize_aurena_asset_url(u, image_size="s") or u for u in raw_images]
    hib_val = extract_highest_bid(raw.get("hib"))
    sp = raw.get("sp")
    current_price = hib_val if hib_val is not None else (float(sp) if sp is not None else None)
    cat_id = raw.get("cat")
    brand_id = raw.get("brd")

    summary: dict[str, Any] = {
        "lot_id": lid,
        "auction_id": aid,
        "lot_number": raw.get("seq"),
        "title": title,
        "starting_price_eur": float(sp) if sp is not None else None,
        "current_highest_bid_eur": hib_val,
        "effective_price_eur": current_price,
        "bid_count": int(raw.get("bc") or 0),
        "end_time_iso": epoch_ms_to_iso(raw.get("et")),
        "has_ended": bool(raw.get("he", False)),
        "shipping_available": raw.get("tca") == "EU_S",
        "category": categories_map.get(cat_id) if (categories_map and cat_id) else None,
        # Always expose the id: subcategories (e.g. 403) are not in aurena's category list, so the
        # name can be null while the id still identifies the category.
        "category_id": cat_id,
        "brand": brands_map.get(brand_id) if (brands_map and brand_id) else None,
        "primary_image_url": images_large[0] if images_large else None,
        "primary_thumbnail_url": images_thumb[0] if images_thumb else None,
        "image_count": len(images_large),
        "web_url": build_lot_web_url(lid, title),
    }
    if auction_title:
        summary["auction_title"] = auction_title

    if include_extra_details:
        desc = strip_html(pick_localized(ld.get("de"), language))
        add_desc = strip_html(pick_localized(ld.get("ade"), language))
        shown_images = images_large if max_image_urls is None else images_large[: max(0, max_image_urls)]
        summary["extra"] = {
            "description": desc or None,
            "additional_description": add_desc or None,
            "additional_description_image_url": normalize_aurena_asset_url(raw.get("aim")),
            "image_urls": shown_images,
            "distribution": raw.get("dis"),
            "category_id": cat_id,
            "brand_id": brand_id,
            "transaction_status": TRANSACTION_STATUS_LABELS.get(
                int(raw.get("ts") or 0), str(raw.get("ts"))
            ),
            "tax_calculation_algorithm": raw.get("tca"),
            "tax_category_id": raw.get("tci"),
            "sales_tax_category_id": raw.get("stci"),
            "auction_fee_category_id": raw.get("afci"),
            "is_highlight": bool(raw.get("ih", False)),
        }
        if len(shown_images) < len(images_large):
            summary["extra"]["image_urls_truncated"] = True  # use get_lot_images for the full list
        # Thumbnails are the same files as image_urls at size "s", so they are not repeated;
        # empty containers are left out instead of being sent as [] / {}.
        if raw.get("pim"):
            summary["extra"]["presigned_image_urls"] = raw["pim"]
        if raw.get("docs"):
            summary["extra"]["documents"] = raw["docs"]
    return summary


def format_auction_summary(
    raw: dict[str, Any],
    *,
    language: str = "de_DE",
    available_lots_map: dict[int, int] | None = None,
    include_extra_details: bool = False,
) -> dict[str, Any]:
    aid = int(raw["auctionId"])
    lang_data = raw.get("langData") or {}
    title = pick_localized(lang_data.get("titles"), language) or f"Auktion {aid}"
    status_id = int(raw.get("statusId") or 0)
    time_info = raw.get("timeInfo") or {}
    loc = raw.get("location") or {}
    images = [normalize_aurena_asset_url(u) or u for u in (raw.get("images") or [])]
    docs_map = raw.get("documents") or {}

    catalog_urls: list[dict[str, str]] = []
    seen_doc_urls: set[str] = set()
    for doc_lang in (language, "de_DE", "en_US"):
        for doc in docs_map.get(doc_lang, []) or []:
            url = normalize_aurena_asset_url(doc.get("url"))
            if url and url not in seen_doc_urls:
                # Prefer www.aurena.at documents if specified, otherwise keep all unique
                room = doc.get("auctionRoom") or DEFAULT_AUCTION_ROOM
                if room == DEFAULT_AUCTION_ROOM or not any(
                    d.get("auctionRoom") == DEFAULT_AUCTION_ROOM and d.get("name") == doc.get("name")
                    for d in (docs_map.get(doc_lang, []) or [])
                ):
                    seen_doc_urls.add(url)
                    catalog_urls.append(
                        {
                            "name": doc.get("name") or "Document.pdf",
                            "language": doc_lang,
                            "auction_room": room,
                            "url": url,
                        }
                    )

    province_code = loc.get("state")
    summary: dict[str, Any] = {
        "auction_id": aid,
        "title": title,
        "short_description": strip_html(pick_localized(lang_data.get("shortDescriptions"), language)) or None,
        "status": AUCTION_STATUS_LABELS.get(status_id, f"STATUS_{status_id}"),
        "status_id": status_id,
        "lot_count": int(raw.get("lotCount") or 0),
        "available_lots": available_lots_map.get(aid) if available_lots_map else None,
        "province": province_code,
        "province_name": PROVINCE_NAMES.get(province_code or "", province_code),
        "city": None if loc.get("city") in (None, "", "0") else loc.get("city"),
        "country_code": loc.get("countryCode"),
        "starting_date_iso": epoch_ms_to_iso(time_info.get("startingDate")),
        "ending_date_iso": epoch_ms_to_iso(time_info.get("endingDate")),
        "primary_image_url": images[0] if images else None,
        "image_count": len(images),
        "documents": catalog_urls,
        "web_url": build_auction_web_url(aid, title),
    }

    if include_extra_details:
        contact = raw.get("contact") or {}
        summary["extra"] = {
            "description": strip_html(pick_localized(lang_data.get("descriptions"), language)) or None,
            "category_highlights": pick_localized(lang_data.get("categoryDescriptions"), language) or None,
            "delivery_terms": strip_html(pick_localized(lang_data.get("deliveryTerms"), language)) or None,
            "inspection_notes": strip_html(pick_localized(lang_data.get("inspectionNotes"), language)) or None,
            "distribution_notes": strip_html(pick_localized(lang_data.get("distributionNotes"), language)) or None,
            "shipping_terms": strip_html(pick_localized(lang_data.get("shippingTerms"), language)) or None,
            "payment_terms": strip_html(pick_localized(lang_data.get("paymentTerms"), language)) or None,
            "inspection_dates": [
                {
                    "from_iso": epoch_ms_to_iso(d.get("from")),
                    "to_iso": epoch_ms_to_iso(d.get("to")),
                    "note": d.get("note"),
                }
                for d in (raw.get("inspectionDates") or [])
            ],
            "distribution_dates": [
                {
                    "from_iso": epoch_ms_to_iso(d.get("from")),
                    "to_iso": epoch_ms_to_iso(d.get("to")),
                    "note": d.get("note"),
                }
                for d in (raw.get("distributionDates") or [])
            ],
            "payment_deadline_iso": epoch_ms_to_iso(time_info.get("paymentDeadlineDate")),
            "location": loc,
            "contact": contact,
            "bidding_steps": raw.get("biddingSteps") or [],
            "image_urls": images,
            "all_documents": docs_map,
        }
    return summary
