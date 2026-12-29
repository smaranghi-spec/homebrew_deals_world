"""Tests for homebrewing deal classification, filtering, price/coupon extraction, and scoring."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from homebrew_bot.models import RawDeal, SourceConfig
from homebrew_bot.services.classifier import (
    classify_deal,
    extract_coupon_code,
    extract_discount_percent,
    extract_prices,
)


class TestClassifier(unittest.TestCase):
    def test_rejects_gaming_and_macos_homebrew_false_positives(self) -> None:
        src = SourceConfig(id="sd", name="Slickdeals", type="rss", require_homebrew_keyword=True)

        nintendo = RawDeal(
            source_id="sd",
            source_name="Slickdeals",
            title="Nintendo Wii Homebrew Channel SD Card Bundle - $9.99",
            url="https://www.amazon.com/dp/B000000001",
        )
        res1 = classify_deal(nintendo, source=src)
        self.assertFalse(res1.accepted)
        self.assertTrue((res1.reject_reason or "").startswith("negative_keyword"))

        macos = RawDeal(
            source_id="sd",
            source_name="Slickdeals",
            title="macOS Homebrew Cask Tutorial Book 50% Off",
            url="https://www.amazon.com/dp/B000000002",
        )
        res2 = classify_deal(macos, source=src)
        self.assertFalse(res2.accepted)

        dnd = RawDeal(
            source_id="sd",
            source_name="Slickdeals",
            title="D&D 5e Homebrew Campaign Book - $15",
            url="https://www.amazon.com/dp/B000000003",
        )
        res3 = classify_deal(dnd, source=src)
        self.assertFalse(res3.accepted)

    def test_extracts_price_discount_coupon_and_category(self) -> None:
        raw = RawDeal(
            source_id="hbf",
            source_name="Homebrew Finds",
            title="KegLand FermZilla 27L Conical Fermenter - $89.99 (was $119.99)",
            url="https://www.morebeer.com/products/fermzilla",
            summary="Use promo code FERM25 for free shipping and extra savings!",
            region_hint="US",
            trusted_deal_feed=True,
        )
        src = SourceConfig(id="hbf", name="Homebrew Finds", type="rss", require_homebrew_keyword=False)
        res = classify_deal(raw, source=src)
        self.assertTrue(res.accepted)
        self.assertEqual(res.category, "fermentation")
        self.assertEqual(res.region, "US")
        self.assertEqual(res.price_text, "$89.99")
        self.assertEqual(res.original_price_text, "$119.99")
        self.assertEqual(res.discount_percent, 25)
        self.assertEqual(res.coupon_code, "FERM25")
        self.assertGreaterEqual(res.score, 75)

    def test_reddit_requires_deal_signal(self) -> None:
        src = SourceConfig(
            id="reddit_hb",
            name="r/Homebrewing",
            type="reddit",
            trusted_deal_feed=False,
            require_homebrew_keyword=False,
            require_deal_keyword=True,
        )
        discussion = RawDeal(
            source_id="reddit_hb",
            source_name="r/Homebrewing",
            title="How long should I dry hop my hazy IPA?",
            url="https://www.reddit.com/r/Homebrewing/comments/abc",
            summary="First time brewing with Citra and Mosaic hops.",
            trusted_deal_feed=False,
        )
        self.assertFalse(classify_deal(discussion, source=src).accepted)

        actual_sale = RawDeal(
            source_id="reddit_hb",
            source_name="r/Homebrewing",
            title="Yakima Valley Hops Flash Sale: 25% off Citra & Mosaic Pellet Hops!",
            url="https://yakimavalleyhops.com/collections/hops",
            summary="Great deal on 2026 crop pellets, use code HOP25",
            trusted_deal_feed=False,
        )
        res = classify_deal(actual_sale, source=src)
        self.assertTrue(res.accepted)
        self.assertEqual(res.category, "ingredients")
        self.assertEqual(res.discount_percent, 25)
        self.assertEqual(res.coupon_code, "HOP25")

    def test_price_and_coupon_helpers(self) -> None:
        deal_p, orig_p, cur = extract_prices("BrewZilla 35L Gen 4 — 399.00 EUR (was 499.00 EUR)")
        self.assertEqual(deal_p, "399.00 EUR")
        self.assertEqual(orig_p, "499.00 EUR")
        self.assertEqual(cur, "EUR")
        self.assertEqual(extract_discount_percent("Save 35% off all corny kegs"), 35)
        self.assertEqual(extract_discount_percent("FermZilla Bundle (Save 20%)"), 20)
        self.assertEqual(extract_coupon_code("Apply code: KEG2026 at checkout"), "KEG2026")
        self.assertIsNone(extract_coupon_code("See code below for details"))


if __name__ == "__main__":
    unittest.main()
