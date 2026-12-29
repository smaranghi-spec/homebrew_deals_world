"""Tests for Italian & European store deal collectors (WooCommerce, PrestaShop, Polsinelli, Pinta)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from homebrew_bot.models import SourceConfig
from homebrew_bot.services.classifier import classify_deal
from homebrew_bot.sources.store_collectors import (
    parse_pinta_news_html,
    parse_polsinelli_html,
    parse_prestashop_offers_html,
    parse_woocommerce_products,
)


class TestStoreCollectors(unittest.TestCase):
    def test_woocommerce_parser_beerewine(self) -> None:
        src = SourceConfig(
            id="beerewine_it",
            name="Beer&Wine Italy",
            type="woocommerce",
            region="IT",
            require_homebrew_keyword=False,
        )
        payload = [
            {
                "name": "Lievito per Sidro M02 7 gr",
                "permalink": "https://www.beerewine.it/lievito-sidro-m02/",
                "is_in_stock": True,
                "short_description": "<p>Lievito secco per sidro</p>",
                "prices": {
                    "sale_price": "105",
                    "regular_price": "200",
                    "currency_minor_unit": 2,
                    "currency_symbol": "€",
                },
                "images": [{"src": "https://www.beerewine.it/wp-content/uploads/m02.jpg"}],
            },
            {
                "name": "Prodotto Esaurito",
                "permalink": "https://www.beerewine.it/esaurito/",
                "is_in_stock": False,
                "prices": {"sale_price": "500", "regular_price": "1000"},
            },
        ]
        deals = parse_woocommerce_products(payload, src)
        self.assertEqual(len(deals), 1)
        self.assertEqual(deals[0].price_hint, "€1.05 (was €2.00)")
        classified = classify_deal(deals[0], source=src)
        self.assertTrue(classified.accepted)
        self.assertEqual(classified.region, "IT")
        self.assertEqual(classified.discount_percent, 48)
        self.assertEqual(classified.category, "ingredients")

    def test_prestashop_parser_bacbrewing(self) -> None:
        src = SourceConfig(
            id="bacbrewing_it",
            name="BacBrewing Italy",
            type="prestashop",
            region="IT",
            require_homebrew_keyword=False,
        )
        html = """
        <article class="product-miniature js-product-miniature">
          <img src="https://www.bacbrewing.com/1321-home.jpg" data-full-size-image-url="https://www.bacbrewing.com/1321-large.jpg" />
          <h3 class="h3 product-title"><a href="https://www.bacbrewing.com/it/602-chiller-clamp.html">Chiller clamp 1-1/2&quot;</a></h3>
          <p class="product-desc">Tubo chiller inox 20% di sconto</p>
          <span class="price">57,05 €</span>
          <span class="regular-price">71,31 €</span>
        </article>
        """
        deals = parse_prestashop_offers_html(html, "https://www.bacbrewing.com/it/offerte", src)
        self.assertEqual(len(deals), 1)
        self.assertEqual(deals[0].image_url, "https://www.bacbrewing.com/1321-large.jpg")
        classified = classify_deal(deals[0], source=src)
        self.assertTrue(classified.accepted)
        self.assertEqual(classified.discount_percent, 20)
        self.assertEqual(classified.region, "IT")

    def test_polsinelli_parser_filters_beer_only(self) -> None:
        src = SourceConfig(
            id="polsinelli_outlet_it",
            name="Polsinelli Italy",
            type="polsinelli",
            region="IT",
            require_homebrew_keyword=True,
        )
        html = """
        <div class="prodotto-box GtmProductClick" data-producturl="outlet-impianto-birra-easy-100-P6655.htm">
          <img data-src="https://data.polsinelli.it/imgprodotto/easy100.jpg" />
          <a class="prodotto-box__nome">OUTLET - Impianto birra Easy 100 touch</a>
          <span class="prodotto-box__prezzo-finale is-discounted">€&nbsp;5245,00</span>
          <span class="prodotto-box__prezzo-base">€&nbsp;6556,00</span>
        </div>
        <div class="prodotto-box GtmProductClick" data-producturl="padella-ghisa-P7083.htm">
          <a class="prodotto-box__nome">Padella Skillet in Ghisa</a>
          <span class="prodotto-box__prezzo-finale">€&nbsp;39,00</span>
        </div>
        """
        raws = parse_polsinelli_html(html, "https://www.polsinelli.it/outlet-S4.htm", src)
        self.assertEqual(len(raws), 2)
        c_beer = classify_deal(raws[0], source=src)
        c_pan = classify_deal(raws[1], source=src)
        self.assertTrue(c_beer.accepted)
        self.assertEqual(c_beer.region, "IT")
        self.assertEqual(c_beer.discount_percent, 20)
        self.assertFalse(c_pan.accepted)

    def test_pinta_news_parser(self) -> None:
        src = SourceConfig(
            id="pinta_news_it",
            name="Pinta.it",
            type="pinta_news",
            region="IT",
            require_homebrew_keyword=False,
            require_deal_keyword=True,
        )
        html = """
        <a href="https://www.pinta.it/it/news/12/323-sconti_grainfather.html">SCONTI GRAINFATHER - Imperdibili sconti sui sistemi all-in-one</a>
        """
        raws = parse_pinta_news_html(html, "https://www.pinta.it/it/news/", src)
        self.assertEqual(len(raws), 1)
        classified = classify_deal(raws[0], source=src)
        self.assertTrue(classified.accepted)
        self.assertEqual(classified.region, "IT")


if __name__ == "__main__":
    unittest.main()
