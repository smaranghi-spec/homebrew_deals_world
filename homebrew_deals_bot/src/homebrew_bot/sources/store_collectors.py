"""E-commerce store deal collectors (WooCommerce API, PrestaShop, Polsinelli, Pinta.it)."""

from __future__ import annotations

import re
from html import unescape
from typing import Any, Optional
from urllib.parse import urljoin

from ..models import RawDeal, SourceConfig
from ..services.affiliate import is_safe_public_url
from .base import DealCollector
from .rss_collector import strip_html


DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
}


def _format_wc_price(raw_minor: Any, minor_unit: int, symbol: str) -> Optional[str]:
    try:
        val = int(str(raw_minor)) / (10**minor_unit)
    except (ValueError, TypeError):
        return None
    if val <= 0:
        return None
    return f"{symbol}{val:.2f}"


def parse_woocommerce_products(
    items: list[dict[str, Any]],
    source: SourceConfig,
    max_items: int = 25,
) -> list[RawDeal]:
    deals: list[RawDeal] = []
    for item in items[:max_items]:
        if not isinstance(item, dict):
            continue
        if item.get("is_in_stock") is False:
            continue

        title = strip_html(str(item.get("name", ""))).strip()
        url = str(item.get("permalink", "")).strip()
        if not title or not is_safe_public_url(url):
            continue

        prices = item.get("prices") or {}
        minor_unit = int(prices.get("currency_minor_unit", 2) or 2)
        symbol = str(prices.get("currency_symbol") or "€")
        sale_str = _format_wc_price(prices.get("sale_price") or prices.get("price"), minor_unit, symbol)
        reg_str = _format_wc_price(prices.get("regular_price"), minor_unit, symbol)

        price_hint: Optional[str] = None
        if sale_str and reg_str and sale_str != reg_str:
            price_hint = f"{sale_str} (was {reg_str})"
        elif sale_str:
            price_hint = sale_str

        images = item.get("images") or []
        image_url: Optional[str] = None
        if images and isinstance(images[0], dict):
            src_img = str(images[0].get("src") or "")
            if is_safe_public_url(src_img):
                image_url = src_img

        summary = strip_html(str(item.get("short_description") or item.get("description") or ""))[:320]

        deals.append(
            RawDeal(
                source_id=source.id,
                source_name=source.name,
                title=title[:220],
                url=url,
                summary=summary,
                image_url=image_url,
                region_hint=source.region,
                default_category=source.default_category,
                trusted_deal_feed=source.trusted_deal_feed,
                price_hint=price_hint,
            )
        )
    return deals


class WooCommerceDealCollector(DealCollector):
    """Fetches on-sale products from any public WooCommerce Store API (/wp-json/wc/store/v1/products)."""

    async def fetch(self, client: object) -> list[RawDeal]:
        if not self.source.url or not is_safe_public_url(self.source.url):
            return []
        resp = await client.get(  # type: ignore[attr-defined]
            self.source.url,
            follow_redirects=True,
            timeout=15.0,
            headers=DEFAULT_HEADERS,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            return []
        return parse_woocommerce_products(data, self.source)


def parse_prestashop_offers_html(
    html_text: str,
    base_url: str,
    source: SourceConfig,
    max_items: int = 25,
) -> list[RawDeal]:
    """Parse standard PrestaShop <article class='product-miniature'> offer cards."""
    articles = re.findall(
        r"<article[^>]*product-miniature[^>]*>.*?</article>",
        html_text,
        re.IGNORECASE | re.DOTALL,
    )
    deals: list[RawDeal] = []

    for art in articles[:max_items]:
        title_m = re.search(
            r'<h\d[^>]*product-title[^>]*>\s*<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
            art,
            re.IGNORECASE | re.DOTALL,
        )
        if not title_m:
            continue
        url = urljoin(base_url, unescape(title_m.group(1)).strip())
        title = strip_html(title_m.group(2)).strip()
        if not title or not is_safe_public_url(url):
            continue

        img_m = re.search(r'data-full-size-image-url\s*=\s*["\']([^"\']+)["\']', art, re.IGNORECASE)
        if not img_m:
            img_m = re.search(r'<img[^>]+src\s*=\s*["\']([^"\']+)["\']', art, re.IGNORECASE)
        image_url: Optional[str] = None
        if img_m:
            cand = urljoin(base_url, unescape(img_m.group(1)).strip())
            if is_safe_public_url(cand):
                image_url = cand

        price_m = re.search(r'<span[^>]*class=["\'][^"\']*\bprice\b[^"\']*["\'][^>]*>(.*?)</span>', art, re.I | re.S)
        reg_m = re.search(r'<span[^>]*class=["\'][^"\']*regular-price[^"\']*["\'][^>]*>(.*?)</span>', art, re.I | re.S)
        sale_p = strip_html(price_m.group(1)) if price_m else ""
        reg_p = strip_html(reg_m.group(1)) if reg_m else ""
        price_hint = f"{sale_p} (was {reg_p})" if (sale_p and reg_p and sale_p != reg_p) else (sale_p or None)

        desc_m = re.search(r'<p[^>]*product-desc[^>]*>(.*?)</p>', art, re.IGNORECASE | re.DOTALL)
        summary = strip_html(desc_m.group(1))[:300] if desc_m else ""

        deals.append(
            RawDeal(
                source_id=source.id,
                source_name=source.name,
                title=title[:220],
                url=url,
                summary=summary,
                image_url=image_url,
                region_hint=source.region,
                default_category=source.default_category,
                trusted_deal_feed=source.trusted_deal_feed,
                price_hint=price_hint,
            )
        )
    return deals


class PrestaShopDealCollector(DealCollector):
    """Fetches discounted products from a PrestaShop /offerte or /prices-drop page."""

    async def fetch(self, client: object) -> list[RawDeal]:
        if not self.source.url or not is_safe_public_url(self.source.url):
            return []
        resp = await client.get(  # type: ignore[attr-defined]
            self.source.url,
            follow_redirects=True,
            timeout=15.0,
            headers=DEFAULT_HEADERS,
        )
        resp.raise_for_status()
        return parse_prestashop_offers_html(resp.text, str(resp.url), self.source)


def parse_polsinelli_html(
    html_text: str,
    base_url: str,
    source: SourceConfig,
    max_items: int = 60,
) -> list[RawDeal]:
    """Parse Polsinelli.it product cards on /offerta-Z1.htm and /outlet-S4.htm."""
    blocks = re.split(r'(?=<div class="prodotto-box GtmProductClick")', html_text)
    deals: list[RawDeal] = []

    for block in blocks[1 : max_items + 1]:
        url_m = re.search(r'data-producturl="([^"]+)"', block, re.IGNORECASE)
        name_m = re.search(
            r'<a[^>]*prodotto-box__nome[^>]*>(.*?)</a>',
            block,
            re.IGNORECASE | re.DOTALL,
        )
        if not url_m or not name_m:
            continue
        url = urljoin(base_url, unescape(url_m.group(1)).strip())
        title = strip_html(name_m.group(1)).strip()
        if not title or not is_safe_public_url(url):
            continue

        img_m = re.search(r'data-src="(https?://[^"]+)"', block, re.IGNORECASE)
        image_url = img_m.group(1) if (img_m and is_safe_public_url(img_m.group(1))) else None

        final_m = re.search(r'prodotto-box__prezzo-finale[^>]*>(.*?)</span>', block, re.IGNORECASE | re.DOTALL)
        base_m = re.search(r'prodotto-box__prezzo-base[^>]*>(.*?)</span>', block, re.IGNORECASE | re.DOTALL)
        sale_p = strip_html(final_m.group(1)).replace("\xa0", " ") if final_m else ""
        reg_p = strip_html(base_m.group(1)).replace("\xa0", " ") if base_m else ""
        price_hint = f"{sale_p} (was {reg_p})" if (sale_p and reg_p and sale_p != reg_p) else (sale_p or None)

        deals.append(
            RawDeal(
                source_id=source.id,
                source_name=source.name,
                title=title[:220],
                url=url,
                summary="",
                image_url=image_url,
                region_hint=source.region,
                default_category=source.default_category,
                trusted_deal_feed=source.trusted_deal_feed,
                price_hint=price_hint,
            )
        )
    return deals


class PolsinelliDealCollector(DealCollector):
    """Fetches discounted beer/homebrewing equipment from Polsinelli.it."""

    async def fetch(self, client: object) -> list[RawDeal]:
        if not self.source.url or not is_safe_public_url(self.source.url):
            return []
        resp = await client.get(  # type: ignore[attr-defined]
            self.source.url,
            follow_redirects=True,
            timeout=15.0,
            headers=DEFAULT_HEADERS,
        )
        resp.raise_for_status()
        return parse_polsinelli_html(resp.text, str(resp.url), self.source)


def parse_pinta_news_html(
    html_text: str,
    base_url: str,
    source: SourceConfig,
    max_items: int = 15,
) -> list[RawDeal]:
    """Parse Pinta.it /it/news/ promo & discount announcements."""
    deals: list[RawDeal] = []
    seen_urls: set[str] = set()
    for match in re.finditer(
        r'<a[^>]+href="(https://www\.pinta\.it/it/news/[^"]+\.html)"[^>]*>(.*?)</a>',
        html_text,
        re.IGNORECASE | re.DOTALL,
    ):
        url = unescape(match.group(1)).strip()
        if url in seen_urls or not is_safe_public_url(url):
            continue
        inner = strip_html(match.group(2)).strip()
        if len(inner) < 8:
            continue
        seen_urls.add(url)

        # Split headline vs short body if present
        title = inner[:140]
        summary = inner[:320]
        deals.append(
            RawDeal(
                source_id=source.id,
                source_name=source.name,
                title=f"Pinta.it: {title}"[:220],
                url=url,
                summary=summary,
                region_hint=source.region,
                default_category=source.default_category,
                trusted_deal_feed=source.trusted_deal_feed,
            )
        )
        if len(deals) >= max_items:
            break
    return deals


class PintaNewsDealCollector(DealCollector):
    """Fetches active promo announcements from Pinta.it."""

    async def fetch(self, client: object) -> list[RawDeal]:
        if not self.source.url or not is_safe_public_url(self.source.url):
            return []
        resp = await client.get(  # type: ignore[attr-defined]
            self.source.url,
            follow_redirects=True,
            timeout=15.0,
            headers=DEFAULT_HEADERS,
        )
        resp.raise_for_status()
        return parse_pinta_news_html(resp.text, str(resp.url), self.source)
