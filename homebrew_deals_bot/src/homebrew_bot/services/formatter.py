"""Telegram HTML message formatters for channel posts, DM alerts, and bot UI."""

from __future__ import annotations

from html import escape
from typing import Optional

from ..models import CATEGORIES, REGION_LABELS, Deal, ScanReport, UserProfile


def _score_badge(score: int) -> str:
    if score >= 80:
        return "🔥 HOT DEAL"
    if score >= 65:
        return "⚡ GREAT DEAL"
    return "🍺 BREW DEAL"


def format_deal_channel_post(
    deal: Deal,
    disclosure: str = "",
    brand_name: str = "Homebrew Deals Worldwide",
    matched_keyword: Optional[str] = None,
    max_length: int = 980,
) -> str:
    """Format a Deal into a clean, high-converting Telegram HTML post (safe for photo captions)."""
    badge = _score_badge(deal.score)
    cat_label = CATEGORIES.get(deal.category, "🍺 Homebrewing")
    region_label = REGION_LABELS.get(deal.region, "🌍 Worldwide")

    lines: list[str] = []
    if matched_keyword:
        lines.append(f"🔔 <b>Keyword Alert:</b> <code>{escape(matched_keyword)}</code>")
    lines.append(f"<b>{badge}</b>  •  {escape(region_label)}")
    lines.append("")
    lines.append(f"<b>{escape(deal.title)}</b>")
    lines.append("")

    # Price / Discount line
    price_parts: list[str] = []
    if deal.price_text:
        price_str = f"💰 <b>{escape(deal.price_text)}</b>"
        if deal.original_price_text:
            price_str += f"  <s>{escape(deal.original_price_text)}</s>"
        price_parts.append(price_str)
    if deal.discount_percent:
        price_parts.append(f"🏷️ <b>-{deal.discount_percent}% OFF</b>")
    if price_parts:
        lines.append("  |  ".join(price_parts))

    if deal.coupon_code:
        lines.append(f"🎟️ Promo Code: <code>{escape(deal.coupon_code)}</code>  <i>(tap to copy)</i>")

    lines.append(f"🏪 Store: <b>{escape(deal.merchant)}</b>")
    lines.append(f"📂 Category: {escape(cat_label)}")

    if deal.summary:
        clean_summary = " ".join(deal.summary.split())
        if len(clean_summary) > 190:
            clean_summary = clean_summary[:187].rstrip() + "..."
        if clean_summary.lower() != deal.title.lower():
            lines.append("")
            lines.append(f"<i>{escape(clean_summary)}</i>")

    lines.append("")
    lines.append(f"👉 <a href=\"{escape(deal.affiliate_url, quote=True)}\">Check Deal at {escape(deal.merchant)}</a>")

    hashtags = [
        "#homebrewing",
        f"#{deal.category}",
        f"#{deal.region.lower()}" if deal.region != "GLOBAL" else "#worldwide",
    ]
    lines.append("")
    lines.append(" ".join(hashtags))

    if disclosure:
        lines.append(f"<i>{escape(disclosure)}</i>")
    elif brand_name:
        lines.append(f"<i>via {escape(brand_name)}</i>")

    text = "\n".join(lines)
    if len(text) <= max_length:
        return text

    # Trim summary if caption exceeds Telegram 1024-char limit
    return text[: max_length - 3].rstrip() + "..."


def format_deals_list(
    deals: list[Deal],
    header: str,
    page: int = 1,
    total_pages: int = 1,
) -> str:
    """Format a compact multi-deal list for /deals and /search replies."""
    if not deals:
        return f"<b>{escape(header)}</b>\n\nNo matching deals found right now. Try broadening your region with /region or check back soon!"

    lines = [f"<b>{escape(header)}</b>  <i>(Page {page}/{max(1, total_pages)})</i>", ""]
    for idx, deal in enumerate(deals, start=1):
        reg_flag = REGION_LABELS.get(deal.region, "🌍").split(" ")[0]
        price_tag = f" — <b>{escape(deal.price_text)}</b>" if deal.price_text else ""
        disc_tag = f" (<b>-{deal.discount_percent}%</b>)" if deal.discount_percent else ""
        coupon_tag = f" | Code: <code>{escape(deal.coupon_code)}</code>" if deal.coupon_code else ""
        lines.append(
            f"{idx}. {reg_flag} <a href=\"{escape(deal.affiliate_url, quote=True)}\">"
            f"<b>{escape(deal.title)}</b></a>{price_tag}{disc_tag}\n"
            f"    🏪 {escape(deal.merchant)} • {escape(CATEGORIES.get(deal.category, deal.category))}{coupon_tag}"
        )
        lines.append("")

    return "\n".join(lines).strip()


def format_user_profile(user: UserProfile, keywords: list[str]) -> str:
    reg = REGION_LABELS.get(user.region, user.region)
    cats = ", ".join(CATEGORIES.get(c, c) for c in user.categories) if user.categories else "None selected"
    alerts_state = "✅ ON" if user.alerts_enabled else "🔕 OFF"
    kw_str = ", ".join(f"<code>{escape(k)}</code>" for k in keywords) if keywords else "<i>None yet (use /watch grainfather)</i>"
    return (
        f"⚙️ <b>Your Homebrew Deals Preferences</b>\n\n"
        f"🌍 <b>Region:</b> {escape(reg)}\n"
        f"🔔 <b>Instant DM Alerts:</b> {alerts_state}\n"
        f"📂 <b>Categories ({len(user.categories)}/{len(CATEGORIES)}):</b> {escape(cats)}\n"
        f"🎯 <b>Keyword Watches:</b> {kw_str}"
    )


def format_scan_report(report: ScanReport) -> str:
    lines = [
        "📡 <b>Deal Scan Completed</b>",
        "",
        f"• Sources checked: <b>{report.sources_checked}</b> (failed: {report.sources_failed})",
        f"• Raw items fetched: <b>{report.raw_items_fetched}</b>",
        f"• Filtered out: <b>{report.filtered_out}</b>",
        f"• Duplicates skipped: <b>{report.duplicates_skipped}</b>",
        f"• New deals saved: <b>{report.new_deals_saved}</b>",
        f"• Published to channel: <b>{report.deals_posted}</b>",
        f"• DM alerts sent: <b>{report.alerts_sent}</b>",
    ]
    if report.errors:
        lines.append("")
        lines.append("⚠️ <b>Source warnings:</b>")
        for err in report.errors[:5]:
            lines.append(f"  - <code>{escape(err[:120])}</code>")
    return "\n".join(lines)


def format_stats_message(stats: dict[str, object], is_admin: bool = False, autopost_enabled: bool = True) -> str:
    lines = [
        "📊 <b>Homebrew Deals Worldwide — Stats</b>",
        "",
        f"🍺 Indexed deals: <b>{stats.get('total_deals', 0)}</b>",
        f"📢 Published to channel: <b>{stats.get('posted_deals', 0)}</b>",
    ]
    if is_admin:
        lines.extend(
            [
                f"👥 Registered bot users: <b>{stats.get('total_users', 0)}</b>",
                f"🔔 Active DM alert users: <b>{stats.get('alert_users', 0)}</b>",
                f"🎯 Active keyword watches: <b>{stats.get('keyword_watches', 0)}</b>",
                f"🤖 Auto-post status: <b>{'✅ ENABLED' if autopost_enabled else '⏸️ PAUSED'}</b>",
            ]
        )

    by_region = stats.get("by_region") or {}
    if isinstance(by_region, dict) and by_region:
        reg_summary = "  •  ".join(f"{k}: {v}" for k, v in by_region.items())
        lines.append(f"🌍 By region: {escape(reg_summary)}")

    last_scan = stats.get("last_scan_at")
    if last_scan:
        lines.append(f"🕒 Last scan (UTC): <code>{escape(str(last_scan))}</code>")

    return "\n".join(lines)
