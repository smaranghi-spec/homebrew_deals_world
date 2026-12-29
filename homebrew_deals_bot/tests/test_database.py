"""Tests for SQLite storage, deduplication, search, and alert matching."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from homebrew_bot.models import Deal
from homebrew_bot.storage.database import Database


def _make_deal(**overrides: object) -> Deal:
    base = dict(
        fingerprint="fp-001",
        title="Grainfather G30 All-in-One Electric Brewing System - $799",
        original_url="https://www.morebeer.com/products/grainfather-g30",
        affiliate_url="https://www.morebeer.com/products/grainfather-g30?ref=test",
        source_id="hbf",
        source_name="Homebrew Finds",
        merchant="MoreBeer",
        category="equipment",
        region="US",
        score=82,
        summary="Stainless steel electric brewing system with Bluetooth controller.",
        price_text="$799",
        discount_percent=20,
        asin=None,
    )
    base.update(overrides)
    return Deal(**base)  # type: ignore[arg-type]


class TestDatabase(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(":memory:")

    def tearDown(self) -> None:
        self.db.close()

    def test_save_and_deduplicate_by_fingerprint_asin_and_title(self) -> None:
        d1 = self.db.save_deal(_make_deal(fingerprint="fp-1", asin="B07PVBG8K1"))
        self.assertIsNotNone(d1)
        self.assertEqual(d1.id, 1)  # type: ignore[union-attr]

        # Same fingerprint -> duplicate
        self.assertIsNone(self.db.save_deal(_make_deal(fingerprint="fp-1", title="Completely different")))

        # Different fingerprint, same recent ASIN -> duplicate
        self.assertIsNone(
            self.db.save_deal(_make_deal(fingerprint="fp-2", title="Inkbird WiFi Temp Controller", asin="B07PVBG8K1"))
        )

        # Different fingerprint, almost identical title -> duplicate
        self.assertIsNone(
            self.db.save_deal(
                _make_deal(
                    fingerprint="fp-3",
                    title="Grainfather G30 All-in-One Electric Brewing System - $799!",
                    asin=None,
                )
            )
        )

        # Genuinely different deal -> saved
        d2 = self.db.save_deal(
            _make_deal(
                fingerprint="fp-4",
                title="5 Gallon Ball Lock Corny Keg 2-Pack - $149",
                category="kegging",
                region="EU",
            )
        )
        self.assertIsNotNone(d2)

    def test_region_filter_and_search(self) -> None:
        self.db.save_deal(_make_deal(fingerprint="us1", region="US", title="US Grainfather G30"))
        self.db.save_deal(_make_deal(fingerprint="eu1", region="EU", title="EU Klarstein Mundschenk 30L"))
        self.db.save_deal(_make_deal(fingerprint="gl1", region="GLOBAL", title="AliExpress Stainless Spunding Valve"))

        eu_deals = self.db.get_recent_deals(region="EU")
        self.assertEqual(len(eu_deals), 2)  # EU + GLOBAL
        self.assertTrue(all(d.region in {"EU", "GLOBAL"} for d in eu_deals))

        found = self.db.search_deals("klarstein", region="EU")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].fingerprint, "eu1")

    def test_alert_matching_by_region_category_and_keyword(self) -> None:
        u_us = self.db.get_or_create_user(101, "us_brewer", "Sam")
        self.db.update_user_region(u_us.user_id, "US")
        self.db.update_user_categories(u_us.user_id, ["kegging"])
        self.db.add_keyword_watch(u_us.user_id, "grainfather")

        u_eu = self.db.get_or_create_user(202, "eu_brewer", "Luca")
        self.db.update_user_region(u_eu.user_id, "EU")
        self.db.update_user_categories(u_eu.user_id, ["equipment"])

        # US Grainfather deal: matches u_us via keyword watch, does NOT match u_eu (wrong region)
        us_deal = _make_deal(fingerprint="us-gf", region="US", category="equipment", score=60)
        matches = self.db.find_matching_alert_users(us_deal)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0][0].user_id, 101)
        self.assertEqual(matches[0][1], "grainfather")

        # Global equipment deal: matches u_eu via category
        global_deal = _make_deal(
            fingerprint="gl-eq",
            region="GLOBAL",
            category="equipment",
            title="Stainless Counterflow Wort Chiller - $65",
            score=70,
        )
        matches_global = self.db.find_matching_alert_users(global_deal)
        self.assertEqual([u.user_id for u, _ in matches_global], [202])


if __name__ == "__main__":
    unittest.main()
