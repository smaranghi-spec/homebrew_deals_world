"""Domain models for Homebrew Deals Bot."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


VALID_REGIONS: tuple[str, ...] = ("GLOBAL", "US", "EU", "IT", "UK", "CA", "AU")

REGION_LABELS: dict[str, str] = {
    "GLOBAL": "🌍 Worldwide (All)",
    "US": "🇺🇸 United States",
    "EU": "🇪🇺 Europe",
    "IT": "🇮🇹 Italy",
    "UK": "🇬🇧 United Kingdom",
    "CA": "🇨🇦 Canada",
    "AU": "🇦🇺 Australia",
}

CATEGORIES: dict[str, str] = {
    "equipment": "⚙️ Kettles & All-in-One",
    "kegging": "🍺 Kegging & Draft",
    "fermentation": "🧪 Fermentation & Temp",
    "ingredients": "🌾 Grain, Hops & Yeast",
    "measuring": "🌡️ Hydrometers & Sensors",
    "bottling": "🍾 Bottling & Cleaning",
    "kits": "📦 Starter Kits & Books",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class SourceConfig:
    id: str
    name: str
    type: str  # "rss" | "reddit"
    region: str = "GLOBAL"
    enabled: bool = True
    url: Optional[str] = None
    subreddit: Optional[str] = None
    trusted_deal_feed: bool = True
    require_homebrew_keyword: bool = True
    require_deal_keyword: bool = False
    default_category: Optional[str] = None
    notes: str = ""


@dataclass
class RawDeal:
    source_id: str
    source_name: str
    title: str
    url: str
    summary: str = ""
    image_url: Optional[str] = None
    published_at: Optional[str] = None
    region_hint: str = "GLOBAL"
    default_category: Optional[str] = None
    trusted_deal_feed: bool = True
    price_hint: Optional[str] = None
    merchant_hint: Optional[str] = None


@dataclass
class Deal:
    fingerprint: str
    title: str
    original_url: str
    affiliate_url: str
    source_id: str
    source_name: str
    merchant: str
    category: str
    region: str
    score: int
    summary: str = ""
    price_text: Optional[str] = None
    original_price_text: Optional[str] = None
    discount_percent: Optional[int] = None
    coupon_code: Optional[str] = None
    currency: Optional[str] = None
    image_url: Optional[str] = None
    asin: Optional[str] = None
    published_at: Optional[str] = None
    created_at: str = field(default_factory=utc_now_iso)
    posted_to_channel: bool = False
    channel_message_id: Optional[int] = None
    id: Optional[int] = None


@dataclass
class UserProfile:
    user_id: int
    username: Optional[str] = None
    first_name: Optional[str] = None
    region: str = "GLOBAL"
    categories: list[str] = field(default_factory=lambda: list(CATEGORIES.keys()))
    alerts_enabled: bool = True
    min_score: int = 45
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)


@dataclass
class ScanReport:
    sources_checked: int = 0
    sources_failed: int = 0
    raw_items_fetched: int = 0
    filtered_out: int = 0
    duplicates_skipped: int = 0
    new_deals_saved: int = 0
    deals_posted: int = 0
    alerts_sent: int = 0
    errors: list[str] = field(default_factory=list)
    new_deals: list[Deal] = field(default_factory=list)
