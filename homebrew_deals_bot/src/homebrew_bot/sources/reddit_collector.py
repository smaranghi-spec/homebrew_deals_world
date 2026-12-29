"""Reddit subreddit deal collector (JSON API with RSS fallback)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from ..models import RawDeal, SourceConfig
from ..services.affiliate import is_safe_public_url
from .base import DealCollector
from .rss_collector import extract_outbound_merchant_url, parse_feed_xml, strip_html


def parse_reddit_json(payload: dict[str, Any], source: SourceConfig, max_items: int = 25) -> list[RawDeal]:
    children = payload.get("data", {}).get("children", [])
    deals: list[RawDeal] = []

    for child in children[:max_items]:
        data = child.get("data", {})
        if not isinstance(data, dict):
            continue
        if data.get("stickied") or data.get("over_18"):
            continue

        title = str(data.get("title", "")).strip()
        selftext = str(data.get("selftext", "")).strip()
        post_url = str(data.get("url", "")).strip()
        permalink = f"https://www.reddit.com{data.get('permalink', '')}"

        if not title:
            continue

        # Prefer direct external store URL over Reddit thread URL
        target_url = post_url
        if "reddit.com" in target_url or "redd.it" in target_url or not is_safe_public_url(target_url):
            extracted = extract_outbound_merchant_url(selftext)
            target_url = extracted or permalink

        image_url: Optional[str] = None
        thumb = str(data.get("thumbnail", ""))
        if thumb.startswith("http") and is_safe_public_url(thumb):
            image_url = thumb
        preview = data.get("preview", {})
        if isinstance(preview, dict):
            images = preview.get("images", [])
            if images and isinstance(images[0], dict):
                src_url = images[0].get("source", {}).get("url", "")
                if src_url:
                    clean_img = src_url.replace("&amp;", "&")
                    if is_safe_public_url(clean_img):
                        image_url = clean_img

        created_utc = data.get("created_utc")
        published_at: Optional[str] = None
        if isinstance(created_utc, (int, float)):
            published_at = datetime.fromtimestamp(created_utc, tz=timezone.utc).isoformat()

        flair = str(data.get("link_flair_text") or "").strip()
        summary_parts = [p for p in (f"[{flair}]" if flair else "", strip_html(selftext)[:320]) if p]
        summary = " ".join(summary_parts)

        deals.append(
            RawDeal(
                source_id=source.id,
                source_name=source.name,
                title=title[:220],
                url=target_url,
                summary=summary,
                image_url=image_url,
                published_at=published_at,
                region_hint=source.region,
                default_category=source.default_category,
                trusted_deal_feed=source.trusted_deal_feed,
            )
        )

    return deals


class RedditDealCollector(DealCollector):
    """Fetches recent posts from a homebrewing subreddit via JSON (fallback: Atom RSS)."""

    async def fetch(self, client: object) -> list[RawDeal]:
        sub = (self.source.subreddit or "").strip().lstrip("r/")
        if not sub:
            return []

        headers = {
            "User-Agent": "python:homebrew-deals-bot:1.0 (worldwide homebrewing deal tracker)",
            "Accept": "application/json, application/atom+xml;q=0.8",
        }

        json_url = f"https://www.reddit.com/r/{sub}/new.json?limit=25"
        try:
            resp = await client.get(json_url, follow_redirects=True, timeout=15.0, headers=headers)  # type: ignore[attr-defined]
            if resp.status_code == 200:
                return parse_reddit_json(resp.json(), self.source)
        except Exception:
            pass

        rss_url = f"https://www.reddit.com/r/{sub}/new/.rss"
        resp = await client.get(rss_url, follow_redirects=True, timeout=15.0, headers=headers)  # type: ignore[attr-defined]
        resp.raise_for_status()
        return parse_feed_xml(resp.text, self.source)
