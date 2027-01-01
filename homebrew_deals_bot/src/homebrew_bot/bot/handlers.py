"""Telegram bot command & callback handlers plus channel/DM publisher."""

from __future__ import annotations

import logging
import math
from typing import Optional
from urllib.parse import quote

import httpx
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError
from telegram.ext import ContextTypes

from ..config import Settings
from ..models import CATEGORIES, REGION_LABELS, VALID_REGIONS, Deal, UserProfile
from ..services.formatter import (
    format_deal_channel_post,
    format_deals_list,
    format_scan_report,
    format_stats_message,
    format_user_profile,
)
from ..services.pipeline import DealPipeline
from ..storage.database import Database

logger = logging.getLogger(__name__)

DEALS_PER_PAGE = 5


class TelegramPublisher:
    """Publishes formatted deals to the Telegram channel and sends DM alerts."""

    def __init__(self, bot: Bot, settings: Settings, db: Database) -> None:
        self.bot = bot
        self.settings = settings
        self.db = db

    def _build_deal_keyboard(self, deal: Deal) -> InlineKeyboardMarkup:
        share_text = f"🍺 {deal.title}"
        if deal.price_text:
            share_text += f" ({deal.price_text})"
        share_target = self.settings.channel_invite_url or deal.affiliate_url
        share_url = f"https://t.me/share/url?url={quote(share_target, safe='')}&text={quote(share_text, safe='')}"

        buttons = [
            [
                InlineKeyboardButton(f"🛒 Grab Deal at {deal.merchant}", url=deal.affiliate_url),
                InlineKeyboardButton("📤 Share", url=share_url),
            ]
        ]
        if self.settings.channel_invite_url:
            buttons.append(
                [InlineKeyboardButton("📢 Join Worldwide Deals Channel", url=self.settings.channel_invite_url)]
            )
        return InlineKeyboardMarkup(buttons)

    async def publish_channel_deal(self, deal: Deal) -> Optional[int]:
        if not self.settings.telegram_channel_id:
            logger.warning("TELEGRAM_CHANNEL_ID is not set; skipping channel publish.")
            return None

        caption = format_deal_channel_post(
            deal=deal,
            disclosure=self.settings.affiliate_disclosure,
            brand_name=self.settings.bot_brand_name,
        )
        markup = self._build_deal_keyboard(deal)

        if deal.image_url:
            try:
                msg = await self.bot.send_photo(
                    chat_id=self.settings.telegram_channel_id,
                    photo=deal.image_url,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=markup,
                )
                return msg.message_id
            except TelegramError as exc:
                logger.info("Image send failed for deal '%s' (%s); falling back to text.", deal.title, exc)

        msg = await self.bot.send_message(
            chat_id=self.settings.telegram_channel_id,
            text=caption,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
            disable_web_page_preview=False,
        )
        return msg.message_id

    async def send_user_alert(
        self,
        user: UserProfile,
        deal: Deal,
        matched_keyword: Optional[str] = None,
    ) -> bool:
        text = format_deal_channel_post(
            deal=deal,
            disclosure=self.settings.affiliate_disclosure,
            brand_name=self.settings.bot_brand_name,
            matched_keyword=matched_keyword,
        )
        markup = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(f"🛒 Grab Deal at {deal.merchant}", url=deal.affiliate_url)],
                [InlineKeyboardButton("🔕 Manage Alerts", callback_data="menu:alerts")],
            ]
        )
        try:
            await self.bot.send_message(
                chat_id=user.user_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
                disable_web_page_preview=False,
            )
            return True
        except Forbidden:
            logger.info("User %s blocked the bot; disabling DM alerts.", user.user_id)
            self.db.set_user_alerts(user.user_id, False)
            return False
        except TelegramError as exc:
            logger.warning("Failed sending DM alert to user %s: %s", user.user_id, exc)
            return False


class BotHandlers:
    """Interactive Telegram user & admin command handlers."""

    def __init__(self, settings: Settings, db: Database, pipeline: DealPipeline) -> None:
        self.settings = settings
        self.db = db
        self.pipeline = pipeline

    def _is_admin(self, user_id: Optional[int]) -> bool:
        return user_id is not None and user_id in self.settings.admin_user_ids

    def _ensure_user(self, update: Update) -> Optional[UserProfile]:
        tg_user = update.effective_user
        if not tg_user:
            return None
        return self.db.get_or_create_user(
            user_id=tg_user.id,
            username=tg_user.username,
            first_name=tg_user.first_name,
        )

    def _main_menu_keyboard(self) -> InlineKeyboardMarkup:
        rows = [
            [
                InlineKeyboardButton("🔥 Latest Deals", callback_data="deals:page:1"),
                InlineKeyboardButton("🌍 Region", callback_data="menu:region"),
            ],
            [
                InlineKeyboardButton("📂 Categories", callback_data="menu:categories"),
                InlineKeyboardButton("🔔 My Alerts", callback_data="menu:alerts"),
            ],
        ]
        if self.settings.channel_invite_url:
            rows.append(
                [InlineKeyboardButton("📢 Join Deals Channel", url=self.settings.channel_invite_url)]
            )
        return InlineKeyboardMarkup(rows)

    def _region_keyboard(self, current_region: str) -> InlineKeyboardMarkup:
        rows: list[list[InlineKeyboardButton]] = []
        row: list[InlineKeyboardButton] = []
        for code in VALID_REGIONS:
            prefix = "✅ " if code == current_region else ""
            row.append(
                InlineKeyboardButton(
                    f"{prefix}{REGION_LABELS[code]}",
                    callback_data=f"set_region:{code}",
                )
            )
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append([InlineKeyboardButton("⬅️ Back to Menu", callback_data="menu:home")])
        return InlineKeyboardMarkup(rows)

    def _categories_keyboard(self, selected: list[str]) -> InlineKeyboardMarkup:
        rows: list[list[InlineKeyboardButton]] = []
        for key, label in CATEGORIES.items():
            mark = "✅" if key in selected else "⬜"
            rows.append([InlineKeyboardButton(f"{mark} {label}", callback_data=f"toggle_cat:{key}")])
        rows.append(
            [
                InlineKeyboardButton("✅ Select All", callback_data="cat_all"),
                InlineKeyboardButton("⬅️ Done", callback_data="menu:home"),
            ]
        )
        return InlineKeyboardMarkup(rows)

    def _alerts_keyboard(self, alerts_enabled: bool) -> InlineKeyboardMarkup:
        toggle_label = "🔕 Pause DM Alerts" if alerts_enabled else "🔔 Enable DM Alerts"
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(toggle_label, callback_data="toggle_alerts")],
                [
                    InlineKeyboardButton("🌍 Change Region", callback_data="menu:region"),
                    InlineKeyboardButton("📂 Categories", callback_data="menu:categories"),
                ],
                [InlineKeyboardButton("⬅️ Back to Menu", callback_data="menu:home")],
            ]
        )

    # ------------------------------------------------------------------
    # User Commands
    # ------------------------------------------------------------------
    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = self._ensure_user(update)
        if not user or not update.message:
            return

        welcome = (
            f"🍺 <b>Welcome to {self.settings.bot_brand_name}!</b>\n\n"
            f"We track the best <b>homebrewing deals worldwide</b> — kettles, all-in-one systems, "
            f"kegging gear, fermenters, hops, yeast, hydrometers & starter kits across the US, EU, UK, Canada & Australia.\n\n"
            f"<b>Quick commands:</b>\n"
            f"• /deals — Browse latest deals for your region\n"
            f"• /search <code>grainfather</code> — Search any gear or brand\n"
            f"• /watch <code>fermzilla</code> — Get instant DM alerts for a keyword\n"
            f"• /region — Filter by US / EU / UK / CA / AU / Worldwide\n"
            f"• /categories — Choose gear categories\n"
            f"• /alerts — Manage your instant notifications\n\n"
            f"<i>{self.settings.affiliate_disclosure}</i>"
        )
        await update.message.reply_text(
            welcome,
            parse_mode=ParseMode.HTML,
            reply_markup=self._main_menu_keyboard(),
        )

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return
        is_admin = self._is_admin(update.effective_user.id if update.effective_user else None)
        text = (
            "📖 <b>Available Commands</b>\n\n"
            "• /deals — Latest deals matching your preferences\n"
            "• /search <code>&lt;keyword&gt;</code> — Search all indexed deals\n"
            "• /region — Choose your shipping region\n"
            "• /categories — Select homebrewing categories\n"
            "• /alerts — View or toggle instant DM alerts\n"
            "• /watch <code>&lt;keyword&gt;</code> — Alert me when a deal matches this keyword\n"
            "• /unwatch <code>&lt;keyword&gt;</code> — Remove a keyword alert\n"
            "• /stats — View catalog statistics"
        )
        if is_admin:
            text += (
                "\n\n🛠️ <b>Admin Commands</b>\n"
                "• /admin — Admin dashboard & source stats\n"
                "• /scan — Scan all sources and publish now\n"
                "• /post <code>&lt;url&gt; [| title | price | region]</code> — Publish a curated affiliate deal\n"
                "• /toggle_autopost — Pause or resume scheduled channel posts"
            )
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)

    async def cmd_deals(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = self._ensure_user(update)
        if not user or not update.message:
            return
        text, markup = self._build_deals_page(user, page=1)
        await update.message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
            disable_web_page_preview=True,
        )

    def _build_deals_page(self, user: UserProfile, page: int) -> tuple[str, InlineKeyboardMarkup]:
        total = self.db.count_deals(region=user.region, categories=user.categories or None)
        total_pages = max(1, math.ceil(total / DEALS_PER_PAGE))
        page = max(1, min(page, total_pages))
        offset = (page - 1) * DEALS_PER_PAGE
        deals = self.db.get_recent_deals(
            region=user.region,
            categories=user.categories or None,
            limit=DEALS_PER_PAGE,
            offset=offset,
        )
        region_name = REGION_LABELS.get(user.region, user.region)
        text = format_deals_list(
            deals=deals,
            header=f"🔥 Latest Homebrew Deals — {region_name}",
            page=page,
            total_pages=total_pages,
        )

        nav_row: list[InlineKeyboardButton] = []
        if page > 1:
            nav_row.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"deals:page:{page - 1}"))
        if page < total_pages:
            nav_row.append(InlineKeyboardButton("Next ➡️", callback_data=f"deals:page:{page + 1}"))

        rows: list[list[InlineKeyboardButton]] = []
        if nav_row:
            rows.append(nav_row)
        rows.append(
            [
                InlineKeyboardButton("🌍 Region", callback_data="menu:region"),
                InlineKeyboardButton("📂 Categories", callback_data="menu:categories"),
            ]
        )
        return text, InlineKeyboardMarkup(rows)

    async def cmd_search(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = self._ensure_user(update)
        if not user or not update.message:
            return
        query = " ".join(context.args or []).strip()
        if len(query) < 2:
            await update.message.reply_text(
                "🔍 Usage: <code>/search grainfather</code> or <code>/search corny keg</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        deals = self.db.search_deals(query=query, region=user.region, limit=8)
        text = format_deals_list(deals=deals, header=f"🔍 Search results for '{query}'")
        await update.message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )

    async def cmd_region(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = self._ensure_user(update)
        if not user or not update.message:
            return
        await update.message.reply_text(
            "🌍 <b>Select your preferred shipping region:</b>\n"
            "<i>Worldwide deals are always included alongside your local region.</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=self._region_keyboard(user.region),
        )

    async def cmd_categories(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = self._ensure_user(update)
        if not user or not update.message:
            return
        await update.message.reply_text(
            "📂 <b>Choose which homebrewing categories you want to follow:</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=self._categories_keyboard(user.categories),
        )

    async def cmd_alerts(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = self._ensure_user(update)
        if not user or not update.message:
            return
        keywords = self.db.get_user_keywords(user.user_id)
        await update.message.reply_text(
            format_user_profile(user, keywords),
            parse_mode=ParseMode.HTML,
            reply_markup=self._alerts_keyboard(user.alerts_enabled),
        )

    async def cmd_watch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = self._ensure_user(update)
        if not user or not update.message:
            return
        keyword = " ".join(context.args or []).strip()
        if len(keyword) < 2:
            await update.message.reply_text(
                "🎯 Usage: <code>/watch grainfather</code> or <code>/watch tilt hydrometer</code>",
                parse_mode=ParseMode.HTML,
            )
            return
        added = self.db.add_keyword_watch(user.user_id, keyword)
        if not user.alerts_enabled:
            self.db.set_user_alerts(user.user_id, True)
        msg = (
            f"✅ Watching <code>{keyword.lower()}</code>! I'll DM you as soon as a matching deal drops."
            if added
            else f"ℹ️ You are already watching <code>{keyword.lower()}</code>."
        )
        await update.message.reply_text(msg, parse_mode=ParseMode.HTML)

    async def cmd_unwatch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = self._ensure_user(update)
        if not user or not update.message:
            return
        keyword = " ".join(context.args or []).strip()
        if not keyword:
            kws = self.db.get_user_keywords(user.user_id)
            if not kws:
                await update.message.reply_text("You have no keyword watches right now.")
                return
            kw_list = ", ".join(f"<code>{k}</code>" for k in kws)
            await update.message.reply_text(
                f"Usage: <code>/unwatch &lt;keyword&gt;</code>\nActive watches: {kw_list}",
                parse_mode=ParseMode.HTML,
            )
            return
        removed = self.db.remove_keyword_watch(user.user_id, keyword)
        msg = (
            f"🗑️ Removed keyword watch <code>{keyword.lower()}</code>."
            if removed
            else f"⚠️ Keyword <code>{keyword.lower()}</code> was not in your watch list."
        )
        await update.message.reply_text(msg, parse_mode=ParseMode.HTML)

    async def cmd_stats(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message:
            return
        is_admin = self._is_admin(update.effective_user.id if update.effective_user else None)
        stats = self.db.get_stats()
        await update.message.reply_text(
            format_stats_message(stats, is_admin=is_admin, autopost_enabled=self.pipeline.is_autopost_enabled()),
            parse_mode=ParseMode.HTML,
        )

    # ------------------------------------------------------------------
    # Admin Commands
    # ------------------------------------------------------------------
    async def cmd_admin(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message or not self._is_admin(update.effective_user.id if update.effective_user else None):
            return
        stats = self.db.get_stats()
        header = format_stats_message(stats, is_admin=True, autopost_enabled=self.pipeline.is_autopost_enabled())
        enabled_sources = sum(1 for s in self.settings.sources if s.enabled)
        extra = (
            f"\n\n⚙️ <b>Configuration</b>\n"
            f"• Active sources: <b>{enabled_sources}/{len(self.settings.sources)}</b>\n"
            f"• Scan interval: <b>{self.settings.scan_interval_minutes} min</b>\n"
            f"• Min auto-post score: <b>{self.settings.min_deal_score}/100</b>\n"
            f"• Max posts/run: <b>{self.settings.max_posts_per_run}</b>\n"
            f"• Amazon regions tagged: <b>{', '.join(self.settings.affiliate.amazon_tags.keys()) or 'None'}</b>"
        )
        await update.message.reply_text(header + extra, parse_mode=ParseMode.HTML)

    async def cmd_scan(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message or not self._is_admin(update.effective_user.id if update.effective_user else None):
            return
        status_msg = await update.message.reply_text("📡 Scanning worldwide homebrewing deal sources...")
        publisher = TelegramPublisher(context.bot, self.settings, self.db)
        async with httpx.AsyncClient() as client:
            report = await self.pipeline.run_scan(
                client=client,
                publisher=publisher,
                publish=True,
                force_publish=True,
            )
        await status_msg.edit_text(format_scan_report(report), parse_mode=ParseMode.HTML)

    async def cmd_post(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message or not self._is_admin(update.effective_user.id if update.effective_user else None):
            return
        raw_arg = update.message.text.partition(" ")[2].strip()
        if not raw_arg:
            await update.message.reply_text(
                "📝 <b>Usage:</b>\n"
                "<code>/post https://store.com/product</code>\n"
                "or with overrides:\n"
                "<code>/post https://store.com/product | Grainfather G30 | $799 | US</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        parts = [p.strip() for p in raw_arg.split("|")]
        url = parts[0]
        custom_title = parts[1] if len(parts) > 1 and parts[1] else None
        custom_price = parts[2] if len(parts) > 2 and parts[2] else None
        custom_region = parts[3].upper() if len(parts) > 3 and parts[3].upper() in VALID_REGIONS else None

        status_msg = await update.message.reply_text("🔗 Fetching product info, applying affiliate tag, and publishing...")
        publisher = TelegramPublisher(context.bot, self.settings, self.db)
        try:
            async with httpx.AsyncClient() as client:
                deal, alerts = await self.pipeline.create_manual_deal(
                    url=url,
                    client=client,
                    custom_title=custom_title,
                    custom_price=custom_price,
                    custom_region=custom_region,
                    publisher=publisher,
                )
        except Exception as exc:
            await status_msg.edit_text(f"❌ Failed to publish deal: <code>{exc}</code>", parse_mode=ParseMode.HTML)
            return

        if deal is None:
            await status_msg.edit_text("❌ Could not process URL.")
            return

        await status_msg.edit_text(
            f"✅ <b>Published to channel!</b>\n\n"
            f"• Title: <b>{deal.title}</b>\n"
            f"• Store: <b>{deal.merchant}</b> ({deal.region})\n"
            f"• Affiliate URL: <code>{deal.affiliate_url}</code>\n"
            f"• DM alerts sent: <b>{alerts}</b>",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_toggle_autopost(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message or not self._is_admin(update.effective_user.id if update.effective_user else None):
            return
        new_state = not self.pipeline.is_autopost_enabled()
        self.pipeline.set_autopost_enabled(new_state)
        await update.message.reply_text(
            f"🤖 Scheduled channel auto-posting is now <b>{'✅ ENABLED' if new_state else '⏸️ PAUSED'}</b>.",
            parse_mode=ParseMode.HTML,
        )

    # ------------------------------------------------------------------
    # Inline Button Callbacks
    # ------------------------------------------------------------------
    async def handle_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query or not query.data:
            return
        await query.answer()

        user = self._ensure_user(update)
        if not user:
            return

        data = query.data
        if data == "menu:home":
            await query.edit_message_text(
                f"🍺 <b>{self.settings.bot_brand_name}</b>\nChoose an action below:",
                parse_mode=ParseMode.HTML,
                reply_markup=self._main_menu_keyboard(),
            )
        elif data == "menu:region":
            await query.edit_message_text(
                "🌍 <b>Select your preferred shipping region:</b>",
                parse_mode=ParseMode.HTML,
                reply_markup=self._region_keyboard(user.region),
            )
        elif data == "menu:categories":
            await query.edit_message_text(
                "📂 <b>Toggle the homebrewing categories you want to follow:</b>",
                parse_mode=ParseMode.HTML,
                reply_markup=self._categories_keyboard(user.categories),
            )
        elif data == "menu:alerts":
            kws = self.db.get_user_keywords(user.user_id)
            await query.edit_message_text(
                format_user_profile(user, kws),
                parse_mode=ParseMode.HTML,
                reply_markup=self._alerts_keyboard(user.alerts_enabled),
            )
        elif data.startswith("set_region:"):
            region = data.split(":", 1)[1]
            if region in VALID_REGIONS:
                self.db.update_user_region(user.user_id, region)
                user.region = region
                await query.edit_message_text(
                    f"✅ Region updated to <b>{REGION_LABELS[region]}</b>!",
                    parse_mode=ParseMode.HTML,
                    reply_markup=self._region_keyboard(region),
                )
        elif data.startswith("toggle_cat:"):
            cat = data.split(":", 1)[1]
            if cat in CATEGORIES:
                cats = list(user.categories)
                if cat in cats:
                    cats.remove(cat)
                else:
                    cats.append(cat)
                self.db.update_user_categories(user.user_id, cats)
                user.categories = cats
                await query.edit_message_reply_markup(reply_markup=self._categories_keyboard(cats))
        elif data == "cat_all":
            all_cats = list(CATEGORIES.keys())
            self.db.update_user_categories(user.user_id, all_cats)
            await query.edit_message_reply_markup(reply_markup=self._categories_keyboard(all_cats))
        elif data == "toggle_alerts":
            new_state = not user.alerts_enabled
            self.db.set_user_alerts(user.user_id, new_state)
            user.alerts_enabled = new_state
            kws = self.db.get_user_keywords(user.user_id)
            await query.edit_message_text(
                format_user_profile(user, kws),
                parse_mode=ParseMode.HTML,
                reply_markup=self._alerts_keyboard(new_state),
            )
        elif data.startswith("deals:page:"):
            try:
                page = int(data.split(":")[-1])
            except ValueError:
                page = 1
            text, markup = self._build_deals_page(user, page=page)
            await query.edit_message_text(
                text,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
                disable_web_page_preview=True,
            )
