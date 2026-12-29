"""Tests for RSS/Atom parser, Reddit parser, HTML metadata, formatter, and async pipeline."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from homebrew_bot.config import AffiliateConfig, Settings
from homebrew_bot.models import Deal, SourceConfig, UserProfile
from homebrew_bot.services.formatter import format_deal_channel_post
from homebrew_bot.services.metadata import parse_html_metadata
from homebrew_bot.services.pipeline import DealPipeline
from homebrew_bot.sources.reddit_collector import parse_reddit_json
from homebrew_bot.sources.rss_collector import parse_feed_xml
from homebrew_bot.storage.database import Database


SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
  <channel>
    <title>Homebrew Finds</title>
    <item>
      <title>Tilt Wireless Hydrometer &amp; Thermometer - $119.99 (Save 15%)</title>
      <link>https://www.homebrewfinds.com/2026/12/tilt-deal</link>
      <description><![CDATA[
        <p>Great price on the Tilt Pro hydrometer! <a href="https://www.amazon.com/dp/B01N25Z0A1?tag=old-20">Buy on Amazon</a></p>
        <img src="https://cdn.example.com/tilt.jpg" />
      ]]></description>
      <pubDate>Mon, 28 Dec 2026 08:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""

SAMPLE_REDDIT_JSON = {
    "data": {
        "children": [
            {
                "data": {
                    "title": "MoreBeer Clearance: 30% Off All Ball Lock Corny Kegs - Code KEG30",
                    "url": "https://www.morebeer.com/category/corny-kegs.html",
                    "selftext": "Great deal on refurbished and new 5 gallon kegs.",
                    "permalink": "/r/brewingdeals/comments/xyz123/keg_sale/",
                    "created_utc": 1798444800,
                    "stickied": False,
                    "over_18": False,
                }
            }
        ]
    }
}


class _FakeResponse:
    def __init__(self, text: str = "", json_data: object = None, status_code: int = 200, url: str = "") -> None:
        self.text = text
        self._json = json_data
        self.status_code = status_code
        self.url = url

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> object:
        return self._json


class _FakeHttpClient:
    async def get(self, url: str, **kwargs: object) -> _FakeResponse:
        if "homebrewfinds" in url:
            return _FakeResponse(text=SAMPLE_RSS, url=url)
        if "reddit.com" in url:
            return _FakeResponse(json_data=SAMPLE_REDDIT_JSON, url=url)
        return _FakeResponse(status_code=404, url=url)


class _RecordingPublisher:
    def __init__(self) -> None:
        self.channel_posts: list[Deal] = []
        self.alerts: list[tuple[int, str, Optional[str]]] = []

    async def publish_channel_deal(self, deal: Deal) -> Optional[int]:
        self.channel_posts.append(deal)
        return len(self.channel_posts)

    async def send_user_alert(
        self,
        user: UserProfile,
        deal: Deal,
        matched_keyword: Optional[str] = None,
    ) -> bool:
        self.alerts.append((user.user_id, deal.title, matched_keyword))
        return True


class TestPipelineAndParsers(unittest.TestCase):
    def test_rss_parser_extracts_outbound_merchant_and_image(self) -> None:
        src = SourceConfig(id="hbf", name="Homebrew Finds", type="rss", region="US")
        items = parse_feed_xml(SAMPLE_RSS, src)
        self.assertEqual(len(items), 1)
        self.assertIn("amazon.com/dp/B01N25Z0A1", items[0].url)
        self.assertEqual(items[0].image_url, "https://cdn.example.com/tilt.jpg")

    def test_reddit_json_parser(self) -> None:
        src = SourceConfig(id="rd", name="r/brewingdeals", type="reddit", subreddit="brewingdeals", region="GLOBAL")
        items = parse_reddit_json(SAMPLE_REDDIT_JSON, src)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://www.morebeer.com/category/corny-kegs.html")

    def test_html_metadata_parser(self) -> None:
        html = """
        <html><head>
          <meta property="og:title" content="BrewZilla Gen 4 35L" />
          <meta property="og:description" content="All-in-one electric brewing system" />
          <meta property="og:image" content="/images/brewzilla.jpg" />
          <meta property="product:price:amount" content="449.99" />
          <meta property="product:price:currency" content="USD" />
        </head></html>
        """
        meta = parse_html_metadata(html, "https://www.kegland.com.au/products/brewzilla")
        self.assertEqual(meta.title, "BrewZilla Gen 4 35L")
        self.assertEqual(meta.image_url, "https://www.kegland.com.au/images/brewzilla.jpg")
        self.assertEqual(meta.price, "USD 449.99")

    def test_formatter_escapes_html_and_respects_caption_limit(self) -> None:
        deal = Deal(
            fingerprint="x",
            title='Brew Kettle <10 Gal> & "Heavy Duty" Lid',
            original_url="https://example.com/deal",
            affiliate_url="https://example.com/deal?tag=mytag&a=1",
            source_id="test",
            source_name="Test",
            merchant="Brew & Co",
            category="equipment",
            region="US",
            score=85,
            summary="A" * 500,
            price_text="$99.99",
            discount_percent=30,
            coupon_code="BREW30",
        )
        formatted = format_deal_channel_post(deal, disclosure="Affiliate disclosure.")
        self.assertLessEqual(len(formatted), 980)
        self.assertIn("&lt;10 Gal&gt;", formatted)
        self.assertIn("BREW30", formatted)
        self.assertIn("tag=mytag&amp;a=1", formatted)

    def test_end_to_end_async_pipeline_with_affiliate_and_alerts(self) -> None:
        sources = [
            SourceConfig(
                id="hbf",
                name="Homebrew Finds",
                type="rss",
                url="https://www.homebrewfinds.com/feed",
                region="US",
                trusted_deal_feed=True,
                require_homebrew_keyword=False,
            ),
            SourceConfig(
                id="rd",
                name="r/brewingdeals",
                type="reddit",
                subreddit="brewingdeals",
                region="GLOBAL",
                trusted_deal_feed=True,
                require_homebrew_keyword=False,
            ),
        ]
        settings = Settings(
            telegram_bot_token="test",
            telegram_channel_id="@test",
            admin_user_ids={1},
            bot_brand_name="Homebrew Deals Worldwide",
            channel_invite_url="",
            affiliate_disclosure="Affiliate link.",
            scan_interval_minutes=30,
            max_posts_per_run=5,
            min_deal_score=45,
            post_delay_seconds=0,
            autopost_enabled=True,
            resolve_redirects=False,
            database_path=Path(":memory:"),
            sources_config_path=Path("config/sources.json"),
            log_level="INFO",
            affiliate=AffiliateConfig(
                amazon_tags={"US": "myhb-20"},
                merchant_templates={"morebeer.com": "https://aff.example/click?u={url}"},
            ),
            sources=sources,
        )

        db = Database(":memory:")
        user = db.get_or_create_user(555, "hophead", "Max")
        db.add_keyword_watch(user.user_id, "tilt")

        pipeline = DealPipeline(settings=settings, db=db)
        publisher = _RecordingPublisher()

        report = asyncio.run(
            pipeline.run_scan(client=_FakeHttpClient(), publisher=publisher, publish=True)
        )
        self.assertEqual(report.sources_checked, 2)
        self.assertEqual(report.sources_failed, 0)
        self.assertEqual(report.new_deals_saved, 2)
        self.assertEqual(report.deals_posted, 2)
        self.assertGreaterEqual(report.alerts_sent, 2)

        # Verify Amazon tag replaced and MoreBeer wrapped
        amz_deal = next(d for d in publisher.channel_posts if "Tilt" in d.title)
        self.assertEqual(amz_deal.affiliate_url, "https://www.amazon.com/dp/B01N25Z0A1?tag=myhb-20")
        mb_deal = next(d for d in publisher.channel_posts if "Corny Kegs" in d.title)
        self.assertTrue(mb_deal.affiliate_url.startswith("https://aff.example/click?u="))

        # Second run should deduplicate both deals cleanly
        report2 = asyncio.run(
            pipeline.run_scan(client=_FakeHttpClient(), publisher=publisher, publish=True)
        )
        self.assertEqual(report2.new_deals_saved, 0)
        self.assertEqual(report2.duplicates_skipped, 2)
        self.assertEqual(report2.deals_posted, 0)
        db.close()


if __name__ == "__main__":
    unittest.main()
