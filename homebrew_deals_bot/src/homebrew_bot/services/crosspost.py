"""Optional async cross-posting to Discord Webhooks and Bluesky (ATProto)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from ..config import Settings
from ..models import CATEGORIES, REGION_LABELS, Deal

logger = logging.getLogger(__name__)


class CrossPoster:
    """Publishes top deals to optional external channels (Discord, Bluesky) to grow traffic."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._bsky_session: Optional[dict[str, str]] = None

    @property
    def enabled(self) -> bool:
        return bool(
            self.settings.discord_webhook_url
            or (self.settings.bluesky_handle and self.settings.bluesky_app_password)
        )

    async def post_deal(self, deal: Deal, client: object) -> dict[str, bool]:
        results: dict[str, bool] = {}
        if self.settings.discord_webhook_url:
            results["discord"] = await self._post_discord(deal, client)
        if self.settings.bluesky_handle and self.settings.bluesky_app_password:
            results["bluesky"] = await self._post_bluesky(deal, client)
        return results

    async def _post_discord(self, deal: Deal, client: object) -> bool:
        region_label = REGION_LABELS.get(deal.region, deal.region)
        cat_label = CATEGORIES.get(deal.category, deal.category)
        desc_parts: list[str] = []
        if deal.price_text:
            price_line = f"**{deal.price_text}**"
            if deal.original_price_text:
                price_line += f" ~~{deal.original_price_text}~~"
            if deal.discount_percent:
                price_line += f" (**-{deal.discount_percent}% OFF**)"
            desc_parts.append(price_line)
        elif deal.discount_percent:
            desc_parts.append(f"**-{deal.discount_percent}% OFF**")
        if deal.coupon_code:
            desc_parts.append(f"Promo Code: `{deal.coupon_code}`")
        if self.settings.channel_invite_url:
            desc_parts.append(f"[Join Telegram Channel]({self.settings.channel_invite_url})")

        embed: dict[str, object] = {
            "title": deal.title[:250],
            "url": deal.affiliate_url,
            "description": "\n".join(desc_parts),
            "color": 0xF59E0B,
            "fields": [
                {"name": "Store", "value": deal.merchant, "inline": True},
                {"name": "Region", "value": region_label, "inline": True},
                {"name": "Category", "value": cat_label, "inline": True},
            ],
            "footer": {"text": self.settings.bot_brand_name},
        }
        if deal.image_url:
            embed["thumbnail"] = {"url": deal.image_url}

        try:
            resp = await client.post(  # type: ignore[attr-defined]
                self.settings.discord_webhook_url,
                json={"embeds": [embed]},
                timeout=10.0,
            )
            return resp.status_code < 400
        except Exception as exc:
            logger.warning("Discord cross-post failed: %s", exc)
            return False

    async def _post_bluesky(self, deal: Deal, client: object) -> bool:
        try:
            if not self._bsky_session:
                auth_resp = await client.post(  # type: ignore[attr-defined]
                    "https://bsky.social/xrpc/com.atproto.server.createSession",
                    json={
                        "identifier": self.settings.bluesky_handle,
                        "password": self.settings.bluesky_app_password,
                    },
                    timeout=10.0,
                )
                auth_resp.raise_for_status()
                data = auth_resp.json()
                self._bsky_session = {
                    "did": data["did"],
                    "accessJwt": data["accessJwt"],
                }

            flag = REGION_LABELS.get(deal.region, "🌍").split(" ")[0]
            price_bit = f" — {deal.price_text}" if deal.price_text else ""
            disc_bit = f" (-{deal.discount_percent}%)" if deal.discount_percent else ""
            text = f"{flag} {deal.title[:160]}{price_bit}{disc_bit}\n\n#homebrewing #beer #deals"
            if len(text) > 295:
                text = text[:292] + "..."

            record = {
                "$type": "app.bsky.feed.post",
                "text": text,
                "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "embed": {
                    "$type": "app.bsky.embed.external",
                    "external": {
                        "uri": deal.affiliate_url,
                        "title": deal.title[:200],
                        "description": f"{deal.merchant} • {self.settings.bot_brand_name}",
                    },
                },
            }
            resp = await client.post(  # type: ignore[attr-defined]
                "https://bsky.social/xrpc/com.atproto.repo.createRecord",
                headers={"Authorization": f"Bearer {self._bsky_session['accessJwt']}"},
                json={
                    "repo": self._bsky_session["did"],
                    "collection": "app.bsky.feed.post",
                    "record": record,
                },
                timeout=10.0,
            )
            return resp.status_code < 400
        except Exception as exc:
            logger.warning("Bluesky cross-post failed: %s", exc)
            return False
