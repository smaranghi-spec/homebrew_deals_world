"""Tests for blog-to-merchant link extraction, summary cleaning, weekly digest, and cross-posting."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from homebrew_bot.config import AffiliateConfig, Settings
from homebrew_bot.models import Deal
from homebrew_bot.services.crosspost import CrossPoster
from homebrew_bot.services.formatter import clean_summary_text, format_weekly_digest
from homebrew_bot.services.metadata import parse_html_metadata
from homebrew_bot.storage.database import Database


class _FakePostResp:
    def __init__(self, status_code: int = 200, data: object = None) -> None:
        self.status_code = status_code
        self._data = data or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError("HTTP error")

    def json(self) -> object:
        return self._data


class _RecordingHttp:
    def __init__(self) -> None:
        self.posts: list[tuple[str, object]] = []

    async def post(self, url: str, **kwargs: object) -> _FakePostResp:
        self.posts.append((url, kwargs.get("json")))
        if "createSession" in url:
            return _FakePostResp(200, {"did": "did:plc:123", "accessJwt": "tok"})
        return _FakePostResp(204, {})


class TestUpgrades(unittest.TestCase):
    def test_blog_page_extracts_direct_merchant_url_and_og_image(self) -> None:
        html = """
        <html><head>
          <meta property="og:title" content="Inkbird ITC-308 Deal" />
          <meta property="og:image" content="https://cdn.example.com/inkbird-hd.jpg" />
        </head><body>
          <a href="https://www.homebrewfinds.com/other">Internal link</a>
          <a href="https://www.amazon.com/dp/B07PVBG8K1?tag=blog-20">Buy on Amazon</a>
        </body></html>
        """
        meta = parse_html_metadata(html, "https://www.homebrewfinds.com/inkbird-deal/")
        self.assertEqual(meta.image_url, "https://cdn.example.com/inkbird-hd.jpg")
        self.assertEqual(meta.merchant_url, "https://www.amazon.com/dp/B07PVBG8K1?tag=blog-20")

    def test_clean_summary_removes_rss_boilerplate(self) -> None:
        raw = "Great price on stainless kegs. The post Keg Sale appeared first on Homebrew Finds."
        cleaned = clean_summary_text(raw, title="Keg Sale")
        self.assertEqual(cleaned, "Great price on stainless kegs.")

    def test_weekly_digest_generation_and_region_interleaving(self) -> None:
        db = Database(":memory:")
        samples = [
            ("US", 95, "Grainfather G30 Electric Brewing System"),
            ("IT", 92, "Polsinelli Pentola Birra 100L Inox"),
            ("AU", 90, "KegLand FermZilla 27L All Rounder"),
            ("US", 88, "Inkbird ITC-308 WiFi Temperature Controller"),
            ("EU", 85, "MashCamp Citra Pellet Hops 500g"),
        ]
        for idx, (reg, score, title) in enumerate(samples):
            db.save_deal(
                Deal(
                    fingerprint=f"fp-{idx}",
                    title=title,
                    original_url=f"https://example.com/{idx}",
                    affiliate_url=f"https://example.com/{idx}?tag=me",
                    source_id=f"src_{reg}",
                    source_name="Test",
                    merchant="Store",
                    category="equipment",
                    region=reg,
                    score=score,
                    price_text="$99",
                    discount_percent=25,
                )
            )
        top = db.get_top_deals_since(days=7, limit=5)
        self.assertEqual(len(top), 5)
        digest = format_weekly_digest(top, brand_name="Homebrew Deals Worldwide", disclosure="Affiliate links.")
        self.assertIn("TOP 5 HOMEBREWING DEALS OF THE WEEK", digest)
        self.assertIn("🥇", digest)
        self.assertIn("#weeklydeals", digest)
        db.close()

    def test_crossposter_discord_and_bluesky(self) -> None:
        settings = Settings(
            telegram_bot_token="x",
            telegram_channel_id="@x",
            admin_user_ids=set(),
            bot_brand_name="Homebrew Deals Worldwide",
            channel_invite_url="https://t.me/test",
            affiliate_disclosure="",
            scan_interval_minutes=30,
            max_posts_per_run=5,
            min_deal_score=45,
            post_delay_seconds=0,
            autopost_enabled=True,
            resolve_redirects=False,
            database_path=Path(":memory:"),
            sources_config_path=Path("config/sources.json"),
            log_level="INFO",
            affiliate=AffiliateConfig(),
            discord_webhook_url="https://discord.com/api/webhooks/123/abc",
            bluesky_handle="brew.bsky.social",
            bluesky_app_password="app-password",
        )
        deal = Deal(
            fingerprint="fp",
            title="Grainfather G30",
            original_url="https://example.com/g30",
            affiliate_url="https://example.com/g30?tag=me",
            source_id="s",
            source_name="S",
            merchant="MoreBeer",
            category="equipment",
            region="US",
            score=95,
            price_text="$799",
            discount_percent=20,
        )
        http = _RecordingHttp()
        cp = CrossPoster(settings)
        self.assertTrue(cp.enabled)
        res = asyncio.run(cp.post_deal(deal, client=http))
        self.assertEqual(res, {"discord": True, "bluesky": True})
        self.assertEqual(len(http.posts), 3)  # Discord + Bluesky auth + Bluesky record


if __name__ == "__main__":
    unittest.main()
