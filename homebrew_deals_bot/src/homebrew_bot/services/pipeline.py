"""End-to-end deal discovery, filtering, affiliate rewriting, publishing, and alerting pipeline."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Optional, Protocol

from ..config import Settings
from ..models import Deal, RawDeal, ScanReport, SourceConfig, UserProfile
from ..sources.base import DealCollector
from ..sources.reddit_collector import RedditDealCollector
from ..sources.rss_collector import RSSDealCollector
from ..sources.store_collectors import (
    PintaNewsDealCollector,
    PolsinelliDealCollector,
    PrestaShopDealCollector,
    WooCommerceDealCollector,
)
from ..storage.database import Database
from .affiliate import AffiliateEngine, is_safe_public_url, strip_www
from .classifier import classify_deal
from .crosspost import CrossPoster
from .metadata import INTERMEDIARY_DEAL_DOMAINS, fetch_page_metadata

logger = logging.getLogger(__name__)


class DealPublisher(Protocol):
    """Abstract publisher interface implemented by TelegramPublisher or dry-run console."""

    async def publish_channel_deal(self, deal: Deal) -> Optional[int]:
        ...

    async def send_user_alert(
        self,
        user: UserProfile,
        deal: Deal,
        matched_keyword: Optional[str] = None,
    ) -> bool:
        ...


def _is_too_old(published_at: Optional[str], max_age_days: int = 14) -> bool:
    """Reject stale RSS items older than max_age_days so the channel only posts active deals."""
    if not published_at:
        return False
    dt: Optional[datetime] = None
    try:
        dt = parsedate_to_datetime(published_at)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        except ValueError:
            return False
    if dt is None:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt < (datetime.now(timezone.utc) - timedelta(days=max_age_days))


def build_collector(source: SourceConfig) -> Optional[DealCollector]:
    if not source.enabled:
        return None
    if source.type == "rss":
        return RSSDealCollector(source)
    if source.type == "reddit":
        return RedditDealCollector(source)
    if source.type == "woocommerce":
        return WooCommerceDealCollector(source)
    if source.type == "prestashop":
        return PrestaShopDealCollector(source)
    if source.type == "polsinelli":
        return PolsinelliDealCollector(source)
    if source.type == "pinta_news":
        return PintaNewsDealCollector(source)
    logger.warning("Unknown source type '%s' for source '%s'", source.type, source.id)
    return None


class DealPipeline:
    """Orchestrates deal ingestion, affiliate monetization, persistence, and distribution."""

    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self.affiliate = AffiliateEngine(
            config=settings.affiliate,
            resolve_redirects=settings.resolve_redirects,
        )
        self.crossposter = CrossPoster(settings)

    def is_autopost_enabled(self) -> bool:
        stored = self.db.get_setting("autopost_enabled", "")
        if stored == "":
            return self.settings.autopost_enabled
        return stored.lower() in {"1", "true", "yes", "on"}

    def set_autopost_enabled(self, enabled: bool) -> None:
        self.db.set_setting("autopost_enabled", "true" if enabled else "false")

    async def run_scan(
        self,
        client: object,
        publisher: Optional[DealPublisher] = None,
        publish: bool = True,
        force_publish: bool = False,
    ) -> ScanReport:
        """Scan all enabled worldwide sources, save new deals, and optionally publish."""
        report = ScanReport()
        collectors = [
            c for src in self.settings.sources if (c := build_collector(src)) is not None
        ]
        report.sources_checked = len(collectors)

        if not collectors:
            return report

        tasks = [self._fetch_source_safe(collector, client) for collector in collectors]
        results = await asyncio.gather(*tasks)

        for collector, raw_items, err in results:
            if err is not None:
                report.sources_failed += 1
                report.errors.append(f"{collector.source.name}: {err}")
                self.db.record_source_run(
                    collector.source.id,
                    status="error",
                    items_fetched=0,
                    new_deals=0,
                    error_message=str(err)[:300],
                )
                continue

            report.raw_items_fetched += len(raw_items)
            source_new = 0
            for raw in raw_items:
                deal, outcome = await self._process_raw_deal(raw, collector.source, client)
                if outcome == "filtered":
                    report.filtered_out += 1
                elif outcome == "duplicate":
                    report.duplicates_skipped += 1
                elif outcome == "saved" and deal is not None:
                    source_new += 1
                    report.new_deals_saved += 1
                    report.new_deals.append(deal)

            self.db.record_source_run(
                collector.source.id,
                status="ok",
                items_fetched=len(raw_items),
                new_deals=source_new,
            )

        if publish and publisher is not None and (force_publish or self.is_autopost_enabled()):
            posted, alerts = await self.publish_pending_deals(publisher, client=client)
            report.deals_posted = posted
            report.alerts_sent = alerts

        return report

    async def _fetch_source_safe(
        self,
        collector: DealCollector,
        client: object,
    ) -> tuple[DealCollector, list[RawDeal], Optional[str]]:
        try:
            items = await collector.fetch(client)
            return collector, items, None
        except Exception as exc:
            logger.warning("Failed fetching source '%s': %s", collector.source.id, exc)
            return collector, [], str(exc)

    async def _process_raw_deal(
        self,
        raw: RawDeal,
        source: Optional[SourceConfig],
        client: object,
    ) -> tuple[Optional[Deal], str]:
        if not is_safe_public_url(raw.url):
            return None, "filtered"

        if _is_too_old(raw.published_at, max_age_days=14):
            return None, "filtered"

        resolved_url = await self.affiliate.resolve_url(raw.url, client=client)
        aff = self.affiliate.rewrite(raw.url, resolved_url=resolved_url)

        classification = classify_deal(
            raw=raw,
            source=source,
            resolved_url=aff.resolved_url,
            affiliate_region=aff.region_detected,
        )
        if not classification.accepted:
            return None, "filtered"

        # Enrich accepted deals: extract direct merchant link from deal blogs & HD og:image
        image_url = raw.image_url
        if client is not None and self.settings.resolve_redirects:
            from urllib.parse import urlparse

            host = strip_www(urlparse(aff.resolved_url).netloc)
            needs_merchant = host in INTERMEDIARY_DEAL_DOMAINS
            needs_image = not image_url
            if needs_merchant or needs_image:
                meta = await fetch_page_metadata(aff.resolved_url, client=client)
                if needs_image and meta.image_url:
                    image_url = meta.image_url
                if needs_merchant and meta.merchant_url:
                    direct_resolved = await self.affiliate.resolve_url(meta.merchant_url, client=client)
                    direct_aff = self.affiliate.rewrite(meta.merchant_url, resolved_url=direct_resolved)
                    aff = direct_aff
                    if direct_aff.region_detected:
                        classification.region = direct_aff.region_detected

        deal = Deal(
            fingerprint=aff.fingerprint,
            title=raw.title,
            original_url=aff.resolved_url,
            affiliate_url=aff.affiliate_url,
            source_id=raw.source_id,
            source_name=raw.source_name,
            merchant=raw.merchant_hint or aff.merchant,
            category=classification.category,
            region=classification.region,
            score=classification.score,
            summary=raw.summary,
            price_text=classification.price_text,
            original_price_text=classification.original_price_text,
            discount_percent=classification.discount_percent,
            coupon_code=classification.coupon_code,
            currency=classification.currency,
            image_url=image_url,
            asin=aff.asin,
            published_at=raw.published_at,
        )

        saved = self.db.save_deal(deal)
        if saved is None:
            return None, "duplicate"
        return saved, "saved"

    async def publish_pending_deals(
        self,
        publisher: DealPublisher,
        client: object | None = None,
    ) -> tuple[int, int]:
        """Publish top unposted deals to the channel, cross-post if configured, and send DM alerts."""
        pending = self.db.get_unposted_deals(
            min_score=self.settings.min_deal_score,
            limit=self.settings.max_posts_per_run,
        )
        posted_count = 0
        alerts_count = 0

        for idx, deal in enumerate(pending):
            if idx > 0 and self.settings.post_delay_seconds > 0:
                await asyncio.sleep(self.settings.post_delay_seconds)

            msg_id = await publisher.publish_channel_deal(deal)
            if deal.id is not None:
                self.db.mark_deal_posted(deal.id, msg_id)
            posted_count += 1

            if client is not None and self.crossposter.enabled:
                await self.crossposter.post_deal(deal, client=client)

            # Dispatch instant DM alerts to matching subscribers
            matches = self.db.find_matching_alert_users(deal)
            for user, matched_kw in matches:
                ok = await publisher.send_user_alert(user, deal, matched_keyword=matched_kw)
                if ok:
                    alerts_count += 1

        return posted_count, alerts_count

    async def create_manual_deal(
        self,
        url: str,
        client: object,
        custom_title: Optional[str] = None,
        custom_price: Optional[str] = None,
        custom_region: Optional[str] = None,
        publisher: Optional[DealPublisher] = None,
    ) -> tuple[Optional[Deal], int]:
        """Process an admin-submitted URL via /post, persist it, and publish immediately."""
        if not is_safe_public_url(url):
            raise ValueError("Invalid or unsafe URL. Please provide a public http/https link.")

        resolved_url = await self.affiliate.resolve_url(url, client=client)
        meta = await fetch_page_metadata(resolved_url, client=client)
        aff = self.affiliate.rewrite(url, resolved_url=resolved_url)

        title = (custom_title or meta.title or f"Homebrewing Deal at {aff.merchant}").strip()
        raw = RawDeal(
            source_id="admin_manual",
            source_name="Curated Deal",
            title=title[:220],
            url=aff.resolved_url,
            summary=meta.description,
            image_url=meta.image_url,
            region_hint=(custom_region or aff.region_detected or "GLOBAL").upper(),
            trusted_deal_feed=True,
            price_hint=custom_price or meta.price,
        )

        # Manual admin deals bypass homebrew/deal rejection filters
        manual_src = SourceConfig(
            id="admin_manual",
            name="Curated Deal",
            type="manual",
            region=raw.region_hint,
            trusted_deal_feed=True,
            require_homebrew_keyword=False,
            require_deal_keyword=False,
        )
        classification = classify_deal(
            raw=raw,
            source=manual_src,
            resolved_url=aff.resolved_url,
            affiliate_region=custom_region.upper() if custom_region else aff.region_detected,
        )

        deal = Deal(
            fingerprint=aff.fingerprint,
            title=raw.title,
            original_url=aff.resolved_url,
            affiliate_url=aff.affiliate_url,
            source_id="admin_manual",
            source_name="Curated Deal",
            merchant=aff.merchant,
            category=classification.category,
            region=custom_region.upper() if custom_region else classification.region,
            score=max(75, classification.score),
            summary=raw.summary,
            price_text=custom_price or classification.price_text,
            original_price_text=classification.original_price_text,
            discount_percent=classification.discount_percent,
            coupon_code=classification.coupon_code,
            currency=classification.currency,
            image_url=raw.image_url,
            asin=aff.asin,
        )

        saved = self.db.save_deal(deal)
        target_deal = saved or deal
        alerts_sent = 0
        if publisher is not None:
            msg_id = await publisher.publish_channel_deal(target_deal)
            if target_deal.id is not None:
                self.db.mark_deal_posted(target_deal.id, msg_id)
            for user, matched_kw in self.db.find_matching_alert_users(target_deal):
                if await publisher.send_user_alert(user, target_deal, matched_keyword=matched_kw):
                    alerts_sent += 1

        return target_deal, alerts_sent
