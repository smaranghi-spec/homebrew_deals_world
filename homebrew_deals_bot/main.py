"""CLI Entrypoint for Homebrew Deals Bot (Worldwide).

Modes:
  python main.py             Run 24/7 interactive Telegram bot + scheduled channel auto-poster
  python main.py --once      Run a single scan & publish cycle to Telegram channel (ideal for GitHub Actions cron)
  python main.py --dry-run   Fetch live worldwide feeds, rewrite affiliate links, and print Telegram posts locally
  python main.py --demo      Offline end-to-end demo using sample worldwide homebrewing deals (no internet/token needed)
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from homebrew_bot.config import Settings, load_settings
from homebrew_bot.models import Deal, RawDeal, SourceConfig, UserProfile
from homebrew_bot.services.formatter import (
    format_deal_channel_post,
    format_scan_report,
    format_weekly_digest,
)
from homebrew_bot.services.pipeline import DealPipeline
from homebrew_bot.storage.database import Database


class ConsoleDryRunPublisher:
    """Prints formatted Telegram posts to stdout instead of sending over Telegram."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.counter = 0

    async def publish_channel_deal(self, deal: Deal) -> Optional[int]:
        self.counter += 1
        print("\n" + "=" * 72)
        print(f"[DRY-RUN CHANNEL POST #{self.counter}] Score: {deal.score}/100 | Region: {deal.region}")
        print("-" * 72)
        print(
            format_deal_channel_post(
                deal=deal,
                disclosure=self.settings.affiliate_disclosure,
                brand_name=self.settings.bot_brand_name,
            )
        )
        print("=" * 72)
        return self.counter

    async def send_user_alert(
        self,
        user: UserProfile,
        deal: Deal,
        matched_keyword: Optional[str] = None,
    ) -> bool:
        kw_note = f" (keyword='{matched_keyword}')" if matched_keyword else ""
        print(f"  -> [DRY-RUN DM ALERT] user_id={user.user_id}{kw_note} -> {deal.title}")
        return True


async def run_once(settings: Settings, dry_run: bool = False) -> None:
    import httpx

    if dry_run:
        settings.post_delay_seconds = 0
    db = Database(settings.database_path if not dry_run else ":memory:")
    # Avoid artificial sleep delays during offline demo
    settings.post_delay_seconds = 0

    pipeline = DealPipeline(settings=settings, db=db)

    try:
        if dry_run:
            publisher = ConsoleDryRunPublisher(settings)
            async with httpx.AsyncClient() as client:
                report = await pipeline.run_scan(
                    client=client,
                    publisher=publisher,
                    publish=True,
                    force_publish=True,
                )
            print("\n" + format_scan_report(report))
        else:
            from telegram import Bot
            from homebrew_bot.bot.handlers import TelegramPublisher

            if not settings.telegram_bot_token or "REPLACE_WITH" in settings.telegram_bot_token:
                raise RuntimeError("TELEGRAM_BOT_TOKEN is required for --once mode.")

            bot = Bot(token=settings.telegram_bot_token)
            async with bot:
                publisher = TelegramPublisher(bot=bot, settings=settings, db=db)
                async with httpx.AsyncClient() as client:
                    report = await pipeline.run_scan(
                        client=client,
                        publisher=publisher,
                        publish=True,
                        force_publish=False,
                    )
            logging.getLogger(__name__).info(
                "One-shot scan finished: saved=%d posted=%d alerts=%d",
                report.new_deals_saved,
                report.deals_posted,
                report.alerts_sent,
            )
    finally:
        db.close()


async def run_offline_demo(settings: Settings) -> None:
    """Run an offline end-to-end verification with realistic worldwide deals."""
    db = Database(":memory:")
    # Seed a demo user watching "fermzilla" in GLOBAL region
    demo_user = db.get_or_create_user(user_id=999001, username="demo_brewer", first_name="Alex")
    db.add_keyword_watch(demo_user.user_id, "fermzilla")

    # Ensure demo affiliate tags are visible even if .env is not configured yet
    if not settings.affiliate.amazon_tags:
        settings.affiliate.amazon_tags = {
            "US": "homebrewus-20",
            "UK": "homebrewuk-21",
            "DE": "homebrewde-21",
        }
    if not settings.affiliate.merchant_templates:
        settings.affiliate.merchant_templates = {
            "morebeer.com": "https://www.avantlink.com/click.php?tt=cl&mi=12345&pw=DEMO&url={url}",
        }

    # Avoid artificial sleep delays during offline demo
    settings.post_delay_seconds = 0

    pipeline = DealPipeline(settings=settings, db=db)
    pipeline.affiliate.resolve_redirects = False

    sample_deals = [
        RawDeal(
            source_id="homebrewfinds_rss",
            source_name="Homebrew Finds",
            title="Inkbird ITC-308 WiFi Digital Temperature Controller - $31.99 (was $49.99, 36% Off)",
            url="https://www.amazon.com/dp/B07PVBG8K1?ref=old_ref&tag=someoneelse-20",
            summary="Dual-stage heating & cooling WiFi fermentation temp controller. Use code BREW308 at checkout.",
            region_hint="US",
            trusted_deal_feed=True,
        ),
        RawDeal(
            source_id="mydealz_homebrew",
            source_name="MyDealz Brauen (DE/EU)",
            title="Klarstein Mundschenk 30L All-in-One Bierbrauen Braukessel - 329.00 EUR (25% Rabatt)",
            url="https://www.amazon.de/gp/product/B0791B2X3K/ref=sr_1_2",
            summary="Complete stainless steel 30L mash tun and boil kettle with circulation pump and wort chiller.",
            region_hint="EU",
            trusted_deal_feed=True,
        ),
        RawDeal(
            source_id="ozbargain_homebrew",
            source_name="OzBargain Homebrew (AU)",
            title="KegLand FermZilla 27L All Rounder Pressure Fermenter Starter Bundle - AU$89 (Save 20%)",
            url="https://www.kegland.com.au/products/fermzilla-27l-all-rounder",
            summary="Pressure-capable PET conical fermenter with floating dip tube and spunding valve.",
            region_hint="AU",
            trusted_deal_feed=True,
        ),
        RawDeal(
            source_id="reddit_brewingdeals",
            source_name="Reddit r/brewingdeals",
            title="MoreBeer Flash Sale: 5 Gallon New Ball Lock Corny Keg - $89.99 (was $119.99)",
            url="https://www.morebeer.com/products/torpedo-ball-lock-keg-5-gal.html?utm_source=reddit",
            summary="Brand new stackable stainless steel 5-gallon Torpedo keg. Free US shipping over $59.",
            region_hint="US",
            trusted_deal_feed=True,
        ),
        RawDeal(
            source_id="hotukdeals_homebrew",
            source_name="HotUKDeals Homebrewing",
            title="Nintendo Switch Homebrew SD Card Mod Kit - £12.99",
            url="https://www.amazon.co.uk/dp/B000000001",
            summary="This non-beer item MUST be automatically rejected by our negative filter!",
            region_hint="UK",
            trusted_deal_feed=True,
        ),
    ]

    src_cfg = SourceConfig(
        id="demo",
        name="Demo",
        type="rss",
        trusted_deal_feed=True,
        require_homebrew_keyword=True,
        require_deal_keyword=False,
    )

    saved_count = 0
    filtered_count = 0
    for raw in sample_deals:
        deal, outcome = await pipeline._process_raw_deal(raw, src_cfg, client=None)
        if outcome == "saved" and deal:
            saved_count += 1
        elif outcome == "filtered":
            filtered_count += 1

    publisher = ConsoleDryRunPublisher(settings)
    posted, alerts = await pipeline.publish_pending_deals(publisher)
    print(
        f"\n[DEMO SUMMARY] Processed={len(sample_deals)} | Saved={saved_count} | "
        f"FilteredOut={filtered_count} (Nintendo rejected!) | Posted={posted} | DM_Alerts={alerts}"
    )
    db.close()


async def run_weekly_digest(settings: Settings, dry_run: bool = False) -> None:
    """Publish a weekly Top 5 Homebrewing Deals recap to the Telegram channel."""
    db = Database(settings.database_path)
    try:
        top_deals = db.get_top_deals_since(days=7, limit=5)
        if not top_deals:
            print("No deals found in the last 7 days for weekly digest.")
            return
        text = format_weekly_digest(
            deals=top_deals,
            brand_name=settings.bot_brand_name,
            disclosure=settings.affiliate_disclosure,
        )
        if dry_run:
            print("\n" + "=" * 72)
            print("[DRY-RUN WEEKLY DIGEST]")
            print("-" * 72)
            print(text)
            print("=" * 72)
            return

        from telegram import Bot
        from telegram.constants import ParseMode

        if not settings.telegram_bot_token or "REPLACE_WITH" in settings.telegram_bot_token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is required for --weekly-digest.")

        bot = Bot(token=settings.telegram_bot_token)
        async with bot:
            await bot.send_message(
                chat_id=settings.telegram_channel_id,
                text=text,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
    finally:
        db.close()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="Homebrew Deals Bot (Worldwide)")
    parser.add_argument("--once", action="store_true", help="Run one scan + channel publish cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="Fetch live feeds and print formatted posts locally")
    parser.add_argument("--demo", action="store_true", help="Run offline demo with sample worldwide deals")
    parser.add_argument("--weekly-digest", action="store_true", help="Publish Top 5 Deals of the Week recap")
    args = parser.parse_args()

    settings = load_settings(base_dir=PROJECT_ROOT)
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )
    # Prevent httpx INFO logs from printing full Telegram bot token URLs
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if args.demo:
        asyncio.run(run_offline_demo(settings))
        return

    if args.weekly_digest:
        asyncio.run(run_weekly_digest(settings, dry_run=args.dry_run))
        return

    if args.dry_run or args.once:
        asyncio.run(run_once(settings, dry_run=args.dry_run))
        return

    from homebrew_bot.bot.app import build_application

    db = Database(settings.database_path)
    # Avoid artificial sleep delays during offline demo
    settings.post_delay_seconds = 0

    pipeline = DealPipeline(settings=settings, db=db)
    app = build_application(settings=settings, db=db, pipeline=pipeline)
    logging.getLogger(__name__).info(
        "Starting %s (interval=%d min, autopost=%s)...",
        settings.bot_brand_name,
        settings.scan_interval_minutes,
        pipeline.is_autopost_enabled(),
    )
    try:
        app.run_polling(drop_pending_updates=True)
    finally:
        db.close()


if __name__ == "__main__":
    main()
