"""Lightweight HTML OpenGraph / metadata extractor for admin /post <url>."""

from __future__ import annotations

from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urljoin

from .affiliate import is_safe_public_url


@dataclass
class PageMetadata:
    title: str = ""
    description: str = ""
    image_url: Optional[str] = None
    price: Optional[str] = None


class _MetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.og_title: str = ""
        self.og_desc: str = ""
        self.og_image: str = ""
        self.og_price: str = ""
        self.og_currency: str = ""
        self.meta_desc: str = ""
        self.html_title: str = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        if tag_l == "title":
            self._in_title = True
            return
        if tag_l != "meta":
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        prop = (attr_map.get("property") or attr_map.get("name") or "").lower().strip()
        content = unescape(attr_map.get("content", "")).strip()
        if not prop or not content:
            return
        if prop in {"og:title", "twitter:title"} and not self.og_title:
            self.og_title = content
        elif prop in {"og:description", "twitter:description"} and not self.og_desc:
            self.og_desc = content
        elif prop == "description" and not self.meta_desc:
            self.meta_desc = content
        elif prop in {"og:image", "twitter:image"} and not self.og_image:
            self.og_image = content
        elif prop in {"product:price:amount", "og:price:amount"} and not self.og_price:
            self.og_price = content
        elif prop in {"product:price:currency", "og:price:currency"} and not self.og_currency:
            self.og_currency = content

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.html_title += data


def parse_html_metadata(html_text: str, base_url: str) -> PageMetadata:
    parser = _MetaParser()
    try:
        parser.feed(html_text[:150_000])
    except Exception:
        pass

    title = (parser.og_title or unescape(parser.html_title)).strip()
    title = " ".join(title.split())[:220]
    desc = (parser.og_desc or parser.meta_desc).strip()
    desc = " ".join(desc.split())[:400]

    image_url: Optional[str] = None
    if parser.og_image:
        joined = urljoin(base_url, parser.og_image)
        if is_safe_public_url(joined):
            image_url = joined

    price: Optional[str] = None
    if parser.og_price:
        price = f"{parser.og_currency} {parser.og_price}".strip() if parser.og_currency else f"${parser.og_price}"

    return PageMetadata(title=title, description=desc, image_url=image_url, price=price)


async def fetch_page_metadata(url: str, client: object) -> PageMetadata:
    if not is_safe_public_url(url):
        return PageMetadata()
    try:
        resp = await client.get(  # type: ignore[attr-defined]
            url,
            follow_redirects=True,
            timeout=10.0,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            },
        )
        if resp.status_code >= 400:
            return PageMetadata()
        return parse_html_metadata(resp.text, str(resp.url))
    except Exception:
        return PageMetadata()
