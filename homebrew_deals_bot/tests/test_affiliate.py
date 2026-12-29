"""Tests for the worldwide affiliate link engine and URL safety checks."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from homebrew_bot.config import AffiliateConfig
from homebrew_bot.services.affiliate import (
    AffiliateEngine,
    extract_asin,
    is_safe_public_url,
)


class TestAffiliateEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.config = AffiliateConfig(
            amazon_tags={
                "US": "brewus-20",
                "UK": "brewuk-21",
                "DE": "brewde-21",
                "IT": "brewit-21",
                "AU": "brewau-22",
            },
            ebay_campid="5339000001",
            aliexpress_deeplink_template="https://s.click.aliexpress.com/deep_link.htm?aff_short_key=KEY&dl_target_url={url}",
            merchant_templates={
                "morebeer.com": "https://www.avantlink.com/click.php?tt=cl&mi=111&pw=222&url={url}",
                "northernbrewer.com": "https://www.awin1.com/cread.php?awinmid=99&awinaffid=77&ued={url}",
            },
            merchant_query_params={
                "kegland.com.au": {"ref": "worldbrew"},
            },
        )
        self.engine = AffiliateEngine(self.config, resolve_redirects=False)

    def test_amazon_us_strips_old_tag_and_canonicalizes_asin(self) -> None:
        url = "https://www.amazon.com/Inkbird-ITC-308/dp/B07PVBG8K1/ref=sr_1_3?tag=competitor-20&utm_source=blog"
        res = self.engine.rewrite(url)
        self.assertEqual(res.asin, "B07PVBG8K1")
        self.assertEqual(res.merchant, "Amazon US")
        self.assertEqual(res.region_detected, "US")
        self.assertTrue(res.monetized)
        self.assertEqual(res.affiliate_url, "https://www.amazon.com/dp/B07PVBG8K1?tag=brewus-20")
        self.assertNotIn("competitor-20", res.affiliate_url)

    def test_amazon_de_maps_to_eu_region(self) -> None:
        url = "https://www.amazon.de/gp/product/B0791B2X3K?psc=1"
        res = self.engine.rewrite(url)
        self.assertEqual(res.asin, "B0791B2X3K")
        self.assertEqual(res.region_detected, "EU")
        self.assertEqual(res.affiliate_url, "https://www.amazon.de/dp/B0791B2X3K?tag=brewde-21")

    def test_amazon_geniuslink_wrapping(self) -> None:
        cfg = AffiliateConfig(
            amazon_tags={"US": "brewus-20"},
            geniuslink_domain="geni.us/mybrew",
        )
        engine = AffiliateEngine(cfg, resolve_redirects=False)
        res = engine.rewrite("https://www.amazon.com/dp/B07PVBG8K1")
        self.assertTrue(res.affiliate_url.startswith("https://geni.us/mybrew?url="))
        self.assertIn("brewus-20", res.affiliate_url)

    def test_merchant_affiliate_template_morebeer(self) -> None:
        url = "https://www.morebeer.com/products/torpedo-keg.html?utm_campaign=deal"
        res = self.engine.rewrite(url)
        self.assertEqual(res.merchant, "MoreBeer")
        self.assertTrue(res.monetized)
        self.assertTrue(res.affiliate_url.startswith("https://www.avantlink.com/click.php?"))
        self.assertNotIn("utm_campaign", res.affiliate_url)

    def test_aliexpress_deeplink(self) -> None:
        url = "https://www.aliexpress.com/item/100500123456.html"
        res = self.engine.rewrite(url)
        self.assertEqual(res.merchant, "AliExpress")
        self.assertEqual(res.region_detected, "GLOBAL")
        self.assertTrue(res.monetized)
        self.assertTrue(res.affiliate_url.startswith("https://s.click.aliexpress.com/deep_link.htm?"))

    def test_ebay_uk_partner_network(self) -> None:
        url = "https://www.ebay.co.uk/itm/1234567890"
        res = self.engine.rewrite(url)
        self.assertEqual(res.region_detected, "UK")
        self.assertTrue(res.monetized)
        self.assertIn("campid=5339000001", res.affiliate_url)
        self.assertIn("mkrid=710-53481-19255-0", res.affiliate_url)

    def test_custom_query_params_kegland(self) -> None:
        url = "https://www.kegland.com.au/products/fermzilla-27l"
        res = self.engine.rewrite(url)
        self.assertEqual(res.merchant, "KegLand")
        self.assertTrue(res.monetized)
        self.assertIn("ref=worldbrew", res.affiliate_url)

    def test_ssrf_url_safety(self) -> None:
        self.assertTrue(is_safe_public_url("https://www.morebeer.com/products/keg"))
        self.assertFalse(is_safe_public_url("http://localhost:8080/admin"))
        self.assertFalse(is_safe_public_url("http://127.0.0.1/secret"))
        self.assertFalse(is_safe_public_url("http://192.168.1.1/"))
        self.assertFalse(is_safe_public_url("http://169.254.169.254/latest/meta-data/"))
        self.assertFalse(is_safe_public_url("file:///etc/passwd"))
        self.assertFalse(is_safe_public_url("javascript:alert(1)"))

    def test_extract_asin(self) -> None:
        self.assertEqual(extract_asin("https://amazon.co.uk/dp/B09ABC1234/ref=abc"), "B09ABC1234")
        self.assertIsNone(extract_asin("https://morebeer.com/products/grainfather"))


if __name__ == "__main__":
    unittest.main()
