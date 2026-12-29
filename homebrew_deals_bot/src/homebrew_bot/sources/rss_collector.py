"""Zero-dependency RSS 2.0 & Atom feed collector with HTML cleaning and image extraction."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from html import unescape
from typing import Optional

from ..models import RawDeal, SourceConfig
from ..services.affiliate import is_safe_public_url
from .base import DealCollector


HTML_TAG_RE = re.compile(r"<[^>]+>")
IMG_SRC_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)
HREF_RE = re.compile(r'<a[^>]+href=["\'](https?://[^"\']+)["\']', re.IGNORECASE)

MERCHANT_HINTS = (
    "amazon.",
    "amzn.to",
    "morebeer.com",
    "northernbrewer.com",
    "homebrewing.org",
    "brewhardware.com",
    "kegland.com.au",
    "yakimavalleyhops.com",
    "williamsbrewing.com",
    "braumarkt.com",
    "brouwland.com",
    "themaltmiller.co.uk",
    "aliexpress.com",
    "ebay.",
)


def strip_html(raw_html: str) -> str:
    text = HTML_TAG_RE.sub(" ", raw_html or "")
    text = unescape(text)
    return " ".join(text.split())


def extract_first_image(html_blob: str) -> Optional[str]:
    m = IMG_SRC_RE.search(html_blob or "")
    if m and is_safe_public_url(m.group(1)):
        return m.group(1)
    return None


def extract_outbound_merchant_url(html_blob: str) -> Optional[str]:
    """If an aggregator RSS description links directly to a merchant (e.g. Amazon/MoreBeer), prefer it."""
    for match in HREF_RE.finditer(html_blob or ""):
        candidate = unescape(match.group(1))
        lower = candidate.lower()
        if any(hint in lower for hint in MERCHANT_HINTS) and is_safe_public_url(candidate):
            return candidate
    return None


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _child_text(elem: ET.Element, *names: str) -> str:
    wanted = {n.lower() for n in names}
    for child in elem:
        if _local_name(child.tag) in wanted and child.text:
            return child.text.strip()
    return ""


def _extract_media_image(elem: ET.Element) -> Optional[str]:
    for child in elem:
        lname = _local_name(child.tag)
        if lname in {"content", "thumbnail", "enclosure"}:
            url = child.attrib.get("url") or child.attrib.get("href") or ""
            mime = child.attrib.get("type", "")
            if url and is_safe_public_url(url):
                if lname == "thumbnail" or mime.startswith("image/") or any(
                    url.lower().split("?")[0].endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp")
                ):
                    return url
    return None


def parse_feed_xml(xml_text: str, source: SourceConfig, max_items: int = 25) -> list[RawDeal]:
    """Parse RSS 2.0 or Atom XML text into RawDeal items."""
    # Sanitize stray control chars that occasionally break strict XML parsers
    cleaned_xml = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", xml_text).strip()
    if not cleaned_xml:
        return []

    root = ET.fromstring(cleaned_xml)
    root_name = _local_name(root.tag)
    deals: list[RawDeal] = []

    if root_name == "rss" or root_name == "rdf":
        channel = root.find("channel")
        items = channel.findall("item") if channel is not None else [
            el for el in root.iter() if _local_name(el.tag) == "item"
        ]
        for item in items[:max_items]:
            title = strip_html(_child_text(item, "title"))
            link = _child_text(item, "link")
            raw_desc = _child_text(item, "encoded", "description", "summary")
            pub_date = _child_text(item, "pubdate", "date")

            if not title or not link:
                continue

            # For deal blogs (e.g. Homebrew Finds), keep merchant link if embedded cleanly
            merchant_url = extract_outbound_merchant_url(raw_desc)
            final_link = merchant_url or link

            image_url = _extract_media_image(item) or extract_first_image(raw_desc)
            summary = strip_html(raw_desc)[:360]

            deals.append(
                RawDeal(
                    source_id=source.id,
                    source_name=source.name,
                    title=title[:220],
                    url=final_link,
                    summary=summary,
                    image_url=image_url,
                    published_at=pub_date or None,
                    region_hint=source.region,
                    default_category=source.default_category,
                    trusted_deal_feed=source.trusted_deal_feed,
                )
            )

    elif root_name == "feed":
        entries = [child for child in root if _local_name(child.tag) == "entry"]
        for entry in entries[:max_items]:
            title = strip_html(_child_text(entry, "title"))
            link = ""
            for child in entry:
                if _local_name(child.tag) == "link":
                    rel = child.attrib.get("rel", "alternate")
                    href = child.attrib.get("href", "")
                    if href and (rel == "alternate" or not link):
                        link = href
            raw_desc = _child_text(entry, "content", "summary")
            pub_date = _child_text(entry, "updated", "published")

            if not title or not link:
                continue

            merchant_url = extract_outbound_merchant_url(raw_desc)
            final_link = merchant_url or link
            image_url = _extract_media_image(entry) or extract_first_image(raw_desc)
            summary = strip_html(raw_desc)[:360]

            deals.append(
                RawDeal(
                    source_id=source.id,
                    source_name=source.name,
                    title=title[:220],
                    url=final_link,
                    summary=summary,
                    image_url=image_url,
                    published_at=pub_date or None,
                    region_hint=source.region,
                    default_category=source.default_category,
                    trusted_deal_feed=source.trusted_deal_feed,
                )
            )

    return deals


class RSSDealCollector(DealCollector):
    """Fetches and parses an RSS/Atom deal feed."""

    async def fetch(self, client: object) -> list[RawDeal]:
        if not self.source.url or not is_safe_public_url(self.source.url):
            return []
        resp = await client.get(  # type: ignore[attr-defined]
            self.source.url,
            follow_redirects=True,
            timeout=15.0,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        resp.raise_for_status()
        return parse_feed_xml(resp.text, self.source, max_items=50)
